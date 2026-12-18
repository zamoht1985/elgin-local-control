from __future__ import annotations

import asyncio
import hmac
import ipaddress
import re
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib import resources
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

import aiohttp
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, model_validator

from . import __version__
from .config import Settings
from .deployment import installation_id, running_on_alwaysdata, wait_for_deployment
from .diagnostics import diagnose
from .ewelink import CALLBACK, EWeLink, EWeLinkError
from .history import ActivityStore

settings = Settings.from_env()
active_installation = installation_id() if running_on_alwaysdata() else None
activity_store = ActivityStore(settings.data_path)
timer_tasks: dict[str, asyncio.Task[None]] = {}
http_session: aiohttp.ClientSession | None = None
ewelink: EWeLink | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global http_session, ewelink
    http_session = aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(limit=16, limit_per_host=8),
        cookie_jar=aiohttp.DummyCookieJar(),
    )
    deployment_task = None
    try:
        if settings.api_token:
            ewelink = EWeLink(activity_store, settings.api_token, settings.public_origin, http_session)
        for timer in activity_store.list_timers(pending_only=True):
            if timer["status"] == "running":
                _fail_timer(timer, "Execução interrompida. Confira o estado do aparelho.")
            else:
                _arm_timer(timer)
        if running_on_alwaysdata():
            deployment_task = asyncio.create_task(wait_for_deployment(active_installation))
        yield
    finally:
        tasks = list(timer_tasks.values())
        if deployment_task is not None:
            tasks.append(deployment_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await http_session.close()
        ewelink = None
        http_session = None


app = FastAPI(title="Elgin Local Control", version=__version__, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=3)
bearer = HTTPBearer(auto_error=False)
SESSION_COOKIE = "elgin_session"
OAUTH_COOKIE = "elgin_smartthings_state"
OAUTH_CALLBACK_PATH = "/api/smartthings/oauth/callback"
SESSION_SECONDS = 60 * 60 * 24 * 30
LOGIN_WINDOW_SECONDS = 60 * 15
LOGIN_MAX_FAILURES = 5
login_failures: OrderedDict[str, deque[float]] = OrderedDict()
LOGIN_MAX_CLIENTS = 2048
MAX_PENDING_TIMERS = 64
TIMER_MAX_LATENESS = timedelta(minutes=5)
write_lock = asyncio.Lock()
smartthings_refresh_lock = asyncio.Lock()
LAN_NETWORKS = tuple(ipaddress.ip_network(block) for block in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


def _same_origin(request: Request) -> bool:
    if request.headers.get("sec-fetch-site") in {"same-site", "cross-site"}:
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        return False
    # A reverse proxy can replace Host and terminate TLS. Use the configured
    # public origin for that case instead of trusting forwarded headers.
    if parsed.scheme == "https" and origin.lower() == settings.public_origin.lower():
        return True
    return parsed.netloc.lower() == request.headers.get("host", "").lower() and (
        parsed.scheme == "https" or (parsed.scheme == "http" and request.url.scheme == "http")
    )


@app.middleware("http")
async def protect_browser(request: Request, call_next):
    path = request.url.path
    unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
    if path.startswith("/api/") and unsafe and not _same_origin(request):
        response = JSONResponse({"detail": "Solicitação de origem não permitida."}, status_code=403)
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if path in {"/", "/lights"} or path.startswith("/api/"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        {key: error[key] for key in ("loc", "msg", "type")}
        for error in exc.errors()
    ]
    return JSONResponse({"detail": details}, status_code=422)


def _session_value(expires_at: int) -> str:
    if not settings.api_token:
        raise RuntimeError("ELGIN_API_TOKEN is not configured")
    payload = f"family:{expires_at}"
    signature = hmac.new(
        settings.api_token.encode(), payload.encode(), sha256
    ).hexdigest()
    return f"{expires_at}.{signature}"


def _valid_session(value: str | None) -> bool:
    if not value or not settings.api_token or not re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{64}", value):
        return False
    try:
        expires_text, supplied_signature = value.split(".", 1)
        expires_at = int(expires_text)
    except (TypeError, ValueError):
        return False
    if expires_at < int(time.time()):
        return False
    expected = _session_value(expires_at).split(".", 1)[1]
    return hmac.compare_digest(supplied_signature, expected)


def require_api_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> None:
    if not settings.api_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ELGIN_API_TOKEN is not configured",
        )
    supplied = credentials.credentials if credentials else ""
    token_valid = hmac.compare_digest(supplied.encode(), settings.api_token.encode())
    session_valid = _valid_session(request.cookies.get(SESSION_COOKIE))
    if not token_valid and not session_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_cloud_credentials() -> tuple[str, str]:
    if not settings.cloud_username or not settings.cloud_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AUX Cloud credentials are not configured",
        )
    return settings.cloud_username, settings.cloud_password


class PowerRequest(BaseModel):
    device_id: Annotated[str, Field(min_length=1, max_length=128)]
    value: bool


class LoginRequest(BaseModel):
    password: Annotated[str, Field(min_length=1, max_length=256)]


class ClimateRequest(BaseModel):
    device_id: Annotated[str, Field(min_length=1, max_length=128)]
    temperature: Annotated[float | None, Field(ge=16, le=32, multiple_of=0.5)] = None
    heating_temperature: Annotated[float | None, Field(ge=16, le=32, multiple_of=0.5)] = None
    mode: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    fan: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    oscillation: Annotated[str | None, Field(min_length=1, max_length=64)] = None

    @model_validator(mode="after")
    def require_a_change(self) -> "ClimateRequest":
        if all(value is None for value in (
            self.temperature, self.heating_temperature, self.mode, self.fan, self.oscillation,
        )):
            raise ValueError("at least one climate value is required")
        return self


class FeatureRequest(BaseModel):
    device_id: Annotated[str, Field(min_length=1, max_length=128)]
    feature: Literal[
        "display", "sleep", "eco", "ionizer", "mildew", "self_clean",
        "vertical_swing", "horizontal_swing", "auxiliary_heat", "child_lock",
        "comfortable_wind",
    ]
    value: bool


class LightLevelRequest(BaseModel):
    device_id: Annotated[str, Field(min_length=1, max_length=128)]
    value: Annotated[int, Field(ge=0, le=100, strict=True)]


class TimerRequest(BaseModel):
    device_id: Annotated[str, Field(min_length=1, max_length=128)]
    device_name: Annotated[str, Field(min_length=1, max_length=128)]
    action: bool
    delay_minutes: Annotated[int, Field(ge=1, le=1440)]


class DevicePreferencesRequest(BaseModel):
    alias: Annotated[str | None, Field(max_length=64)] = None

    @model_validator(mode="after")
    def normalize_alias(self) -> "DevicePreferencesRequest":
        if self.alias is not None:
            self.alias = self.alias.strip() or None
        return self


def _is_smartthings(device_id: str) -> bool:
    return device_id.startswith("smartthings:")


def _aux_client():
    from .cloud import AuxCloudClient

    return AuxCloudClient(settings.cloud_region, session=http_session)


def _smartthings_oauth_manager():
    from .smartthings_oauth import SmartThingsOAuthManager

    return SmartThingsOAuthManager(
        activity_store,
        client_id=settings.smartthings_client_id,
        client_secret=settings.smartthings_client_secret,
        redirect_uri=settings.smartthings_redirect_uri,
        encryption_secret=settings.smartthings_encryption_key or settings.api_token,
        refresh_lock=smartthings_refresh_lock,
    )


def _smartthings_client():
    from .smartthings import SmartThingsClient

    oauth = _smartthings_oauth_manager()
    if oauth.is_connected():
        return SmartThingsClient(token_provider=oauth.access_token, session=http_session)
    if settings.smartthings_token:
        return SmartThingsClient(settings.smartthings_token, session=http_session)
    raise RuntimeError("SmartThings is not connected")


def _smartthings_available() -> bool:
    return bool(settings.smartthings_token) or _smartthings_oauth_manager().is_connected()


async def _set_power_by_provider(device_id: str, value: bool) -> dict[str, object]:
    if device_id.startswith("ewelink:"):
        if not ewelink:
            raise ValueError("eWeLink indisponível.")
        return await ewelink.set_power_confirmed(device_id, value)
    if _is_smartthings(device_id):
        return await _smartthings_client().set_power_confirmed(
            device_id.removeprefix("smartthings:"), value
        )
    username, password = require_cloud_credentials()
    return await _aux_client().set_power_confirmed(
        username, password, value, endpoint_id=device_id
    )


def _fail_timer(timer: dict, message: str) -> None:
    activity_store.update_timer(timer["id"], "failed", message)
    activity_store.record_event(
        timer["device_id"], timer["device_name"], "timer_error",
        "Falha ao executar timer", {"timer_id": timer["id"], "error": message},
    )


async def _execute_timer(timer_id: str) -> None:
    timer = activity_store.get_timer(timer_id)
    if not timer or timer["status"] != "pending":
        return
    execute_at = datetime.fromisoformat(timer["execute_at"])
    delay = max(0.0, (execute_at - datetime.now(timezone.utc)).total_seconds())
    try:
        await asyncio.sleep(delay)
        async with write_lock:
            timer = activity_store.get_timer(timer_id)
            if not timer or timer["status"] != "pending":
                return
            if datetime.now(timezone.utc) - execute_at > TIMER_MAX_LATENESS:
                _fail_timer(timer, "O horário programado passou enquanto o servidor estava indisponível ou ocupado.")
                return
            if settings.read_only:
                _fail_timer(timer, "O servidor está em modo somente leitura.")
                return
            activity_store.update_timer(timer_id, "running")
            result = await _set_power_by_provider(timer["device_id"], timer["action"])
        if not result["confirmed"]:
            raise RuntimeError("device did not confirm requested state")
        activity_store.update_timer(timer_id, "completed")
        activity_store.record_event(
            timer["device_id"],
            result["device"]["name"],
            "timer",
            "Timer ligou o aparelho" if timer["action"] else "Timer desligou o aparelho",
            {"timer_id": timer_id, "action": timer["action"]},
        )
    except asyncio.CancelledError:
        current = activity_store.get_timer(timer_id)
        if current and current["status"] == "running":
            _fail_timer(current, "Execução interrompida. Confira o estado do aparelho.")
        raise
    except Exception:
        if timer:
            _fail_timer(timer, "O aparelho não confirmou a execução do timer.")
    finally:
        timer_tasks.pop(timer_id, None)


def _arm_timer(timer: dict[str, object]) -> None:
    timer_id = str(timer["id"])
    if timer_id not in timer_tasks or timer_tasks[timer_id].done():
        timer_tasks[timer_id] = asyncio.create_task(_execute_timer(timer_id))


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def control_panel() -> str:
    return resources.files("elgin_control").joinpath("static/index.html").read_text(
        encoding="utf-8"
    )


@app.get("/assets/app.js", include_in_schema=False)
async def dashboard_script() -> Response:
    content = resources.files("elgin_control").joinpath("static/app.js").read_text(
        encoding="utf-8"
    )
    return Response(content=content, media_type="text/javascript")


@app.get("/lights", response_class=HTMLResponse, include_in_schema=False)
async def lights_panel() -> str:
    return resources.files("elgin_control").joinpath("static/lights.html").read_text(
        encoding="utf-8"
    )


@app.get("/assets/lights.js", include_in_schema=False)
async def lights_script() -> Response:
    content = resources.files("elgin_control").joinpath("static/lights.js").read_text(
        encoding="utf-8"
    )
    return Response(content=content, media_type="text/javascript")


@app.get("/assets/app-icon.svg", include_in_schema=False)
async def app_icon_svg() -> Response:
    content = resources.files("elgin_control").joinpath("static/app-icon.svg").read_text(
        encoding="utf-8"
    )
    return Response(content=content, media_type="image/svg+xml")


@app.get("/assets/app-icon-180.png", include_in_schema=False)
async def app_icon_png() -> Response:
    content = resources.files("elgin_control").joinpath("static/app-icon-180.png").read_bytes()
    return Response(content=content, media_type="image/png")


@app.get("/manifest.webmanifest", include_in_schema=False)
async def web_app_manifest() -> Response:
    content = resources.files("elgin_control").joinpath(
        "static/manifest.webmanifest"
    ).read_text(encoding="utf-8")
    return Response(content=content, media_type="application/manifest+json")


@app.get("/api/health")
async def health(response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "status": "ok",
        "version": __version__,
        "read_only": settings.read_only,
        "deployment": active_installation,
    }


@app.get("/api/auth/session")
async def auth_session(request: Request) -> dict[str, bool]:
    return {"authenticated": _valid_session(request.cookies.get(SESSION_COOKIE))}


@app.post("/api/auth/login")
async def auth_login(request: Request, login: LoginRequest) -> Response:
    if not settings.family_password or not settings.api_token:
        raise HTTPException(status_code=503, detail="family login is not configured")

    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    failures = login_failures.get(client, deque())
    while failures and now - failures[0] > LOGIN_WINDOW_SECONDS:
        failures.popleft()
    if len(failures) >= LOGIN_MAX_FAILURES:
        raise HTTPException(status_code=429, detail="too many login attempts; try later")
    if not hmac.compare_digest(login.password.encode(), settings.family_password.encode()):
        failures.append(now)
        login_failures[client] = failures
        login_failures.move_to_end(client)
        if len(login_failures) > LOGIN_MAX_CLIENTS:
            login_failures.popitem(last=False)
        raise HTTPException(status_code=401, detail="invalid password")

    login_failures.pop(client, None)
    expires_at = int(time.time()) + SESSION_SECONDS
    response = JSONResponse({"authenticated": True})
    response.set_cookie(
        SESSION_COOKIE,
        _session_value(expires_at),
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    return response


@app.post("/api/auth/logout")
async def auth_logout() -> Response:
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, samesite="strict")
    return response


class EWeLinkCredentials(BaseModel):
    app_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    secret: str = Field(min_length=1, max_length=256)


def _ewelink_admin(credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer())) -> EWeLink:
    if not settings.api_token or not hmac.compare_digest(credentials.credentials.encode(), settings.api_token.encode()):
        raise HTTPException(403, "Acesso administrativo necessário.")
    if not ewelink:
        raise HTTPException(503, "eWeLink indisponível.")
    return ewelink


@app.post("/api/ewelink/oauth/start")
async def ewelink_start(body: EWeLinkCredentials, client: EWeLink = Depends(_ewelink_admin)):
    return {"url": await client.start(body.app_id, body.secret)}


@app.get(CALLBACK)
async def ewelink_callback(
    state: str = Query(pattern=r"^[0-9a-f]{48}$"),
    region: str = Query(max_length=2),
    code: str = Query(min_length=1, max_length=512),
):
    if not ewelink:
        raise HTTPException(503, "eWeLink indisponível.")
    try:
        await ewelink.exchange(state, region, code)
    except Exception as exc:
        raise HTTPException(400, "Não foi possível concluir a conexão. Inicie uma nova autorização.") from exc
    return HTMLResponse('<meta charset="utf-8"><p>eWeLink conectado. Volte ao computador para selecionar as luzes.</p>')


@app.post("/api/ewelink/channels")
async def ewelink_channels(
    selected: list[str] | None = None, client: EWeLink = Depends(_ewelink_admin),
):
    try:
        return await client.configure(selected)
    except (EWeLinkError, aiohttp.ClientError, TimeoutError) as exc:
        raise HTTPException(502, "Verifique a conexão e a seleção de canais do eWeLink.") from exc


@app.get("/api/smartthings/oauth/start", dependencies=[Depends(require_api_token)])
async def smartthings_oauth_start() -> Response:
    try:
        url = _smartthings_oauth_manager().authorization_url()
        state = parse_qs(urlsplit(url).query)["state"][0]
    except Exception as exc:
        raise HTTPException(status_code=503, detail="A conexão SmartThings não está configurada.") from exc
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        OAUTH_COOKIE, sha256(state.encode()).hexdigest(), max_age=600,
        httponly=True, secure=True, samesite="lax", path=OAUTH_CALLBACK_PATH,
    )
    return response


@app.get(OAUTH_CALLBACK_PATH)
async def smartthings_oauth_callback(
    request: Request,
    code: str | None = Query(default=None, max_length=2048),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=128),
) -> Response:
    cookie = request.cookies.get(OAUTH_COOKIE, "")
    if not state or not hmac.compare_digest(cookie.encode(), sha256(state.encode()).hexdigest().encode()):
        raise HTTPException(status_code=400, detail="Inicie a conexão SmartThings no mesmo navegador.")
    oauth = _smartthings_oauth_manager()
    if error:
        try:
            oauth.verify_state(state)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="A sessão da conexão SmartThings expirou.") from exc
        outcome = "denied"
    else:
        if not code:
            raise HTTPException(status_code=400, detail="O SmartThings não enviou um código de autorização.")
        try:
            async with smartthings_refresh_lock:
                await oauth.exchange_code(code, state)
        except Exception as exc:
            raise HTTPException(status_code=502, detail="O SmartThings não confirmou a autorização.") from exc
        outcome = "connected"
    response = RedirectResponse(f"/?smartthings={outcome}", status_code=303)
    response.delete_cookie(OAUTH_COOKIE, path=OAUTH_CALLBACK_PATH, secure=True, httponly=True, samesite="lax")
    return response


@app.get("/api/smartthings/status", dependencies=[Depends(require_api_token)])
async def smartthings_oauth_status() -> dict[str, object]:
    oauth = _smartthings_oauth_manager()
    return {
        "oauth_configured": oauth.configured,
        "connected": oauth.is_connected(),
        "pat_fallback": bool(settings.smartthings_token),
        "durable_storage": str(settings.data_path).startswith("/var/data/"),
    }


@app.delete("/api/smartthings/connection", dependencies=[Depends(require_api_token)])
async def smartthings_oauth_disconnect() -> dict[str, bool]:
    async with smartthings_refresh_lock:
        _smartthings_oauth_manager().disconnect()
    return {"disconnected": True}


@app.post("/api/devices/diagnose")
async def diagnose_device(
    ip: str = Query(...),
    mac: str | None = Query(default=None),
    _: None = Depends(require_api_token),
) -> dict[str, object]:
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Informe um endereço IPv4 válido.") from exc
    if str(address) not in settings.diagnostic_targets or not any(
        address in network for network in LAN_NETWORKS
    ):
        raise HTTPException(status_code=403, detail="Endereço não autorizado para diagnóstico da rede local.")
    if mac is not None and not re.fullmatch(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}", mac):
        raise HTTPException(status_code=422, detail="Informe um MAC no formato AA:BB:CC:DD:EE:FF.")
    result = await diagnose(str(address), mac=mac, timeout=settings.probe_timeout)
    return result.to_dict()


def _smartthings_failure(exc: Exception) -> str:
    from .smartthings import SmartThingsHTTPError, SmartThingsUnauthorized
    from .smartthings_oauth import SmartThingsGrantRejected, SmartThingsOAuthError

    if isinstance(exc, (SmartThingsGrantRejected, SmartThingsUnauthorized)):
        return SMARTTHINGS_REJECTED
    if isinstance(exc, SmartThingsHTTPError):
        if exc.status == 402:
            return SMARTTHINGS_PLAN
        return f"O SmartThings recusou a consulta (HTTP {exc.status})."
    if isinstance(exc, SmartThingsOAuthError):
        return "Falha na renovação da autorização do SmartThings."
    if isinstance(exc, aiohttp.ClientSSLError):
        return "Falha na conexão segura com o SmartThings."
    if isinstance(exc, (aiohttp.ClientError, TimeoutError)):
        return "Falha de comunicação com o SmartThings."
    return "Não foi possível consultar o SmartThings."


SMARTTHINGS_REJECTED = "O SmartThings recusou a autorização. Reconecte a conta Samsung."
SMARTTHINGS_PLAN = "SmartThings bloqueado (HTTP 402). Verifique o plano e a cota da API Samsung."


@app.get("/api/cloud/devices", dependencies=[Depends(require_api_token)])
async def cloud_devices() -> dict[str, object]:
    devices: list[dict[str, object]] = []
    errors: dict[str, str] = {}
    if settings.cloud_username and settings.cloud_password:
        try:
            discovery = await _aux_client().discover(
                settings.cloud_username, settings.cloud_password
            )
            for family in discovery.get("families", []):
                devices.extend(family.get("devices", []))
                devices.extend(family.get("shared_devices", []))
        except Exception:
            errors["aux_cloud"] = "Não foi possível consultar a integração Elgin."
    direct_lights = ewelink and ewelink.enabled()
    if direct_lights:
        try:
            lights = await ewelink.read_all_states()
            devices.extend(item["device"] for item in lights["devices"])
        except Exception:
            errors["ewelink"] = "Não foi possível consultar o eWeLink."
    if _smartthings_available():
        try:
            samsung = await _smartthings_client().list_controllable_devices()
            devices.extend(device.public_dict() for device in samsung if not direct_lights or device.category != "light")
        except Exception as exc:
            errors["smartthings"] = _smartthings_failure(exc)
    return {"devices": [_public_device(device) for device in devices], "provider_errors": errors}


def _public_device(device: dict) -> dict:
    return {key: value for key, value in device.items() if key != "mac"}


def _public_state(state: dict) -> dict:
    return {key: value for key, value in state.items() if key != "raw_state"}


def _public_command(result: dict) -> dict:
    return {
        **result, "device": _public_device(result["device"]),
        **{key: _public_state(result[key]) for key in ("before", "after") if key in result},
    }


def _prepare_device_states(devices: list[dict]) -> list[dict]:
    aliases = activity_store.list_device_aliases()
    compact = []
    for item in devices:
        device = _public_device(item["device"])
        alias = aliases.get(device["endpoint_id"])
        if alias:
            device["original_name"] = device["name"]
            device["name"] = alias
        state = item.get("state")
        if state is None:
            compact.append({"device": device, "state": None, "error": "Equipamento indisponível."})
            continue
        activity_store.observe_state(device["endpoint_id"], device["name"], state)
        compact.append({"device": device, "state": _public_state(state)})
    return compact


async def _read_aux_states() -> dict:
    return await _aux_client().read_all_states(*require_cloud_credentials())


async def _read_smartthings_states(scope: str) -> dict:
    client = _smartthings_client()
    if scope == "lights":
        return await client.read_all_states(category="light")
    if ewelink and ewelink.enabled():
        return await client.read_all_states(category="air_conditioner")
    return await client.read_all_states()


@app.get("/api/cloud/state", dependencies=[Depends(require_api_token)])
async def cloud_state(
    response: Response, scope: Literal["all", "lights", "elgin", "without_smartthings"] = "all",
) -> dict[str, object]:
    sources = {}
    if scope != "lights" and settings.cloud_username and settings.cloud_password:
        sources["aux_cloud"] = _read_aux_states()
    direct_lights = ewelink and ewelink.enabled()
    if direct_lights and scope != "elgin":
        sources["ewelink"] = ewelink.read_all_states()
    if (scope == "all" or (scope == "lights" and not direct_lights)) and _smartthings_available():
        sources["smartthings"] = _read_smartthings_states(scope)
    if not sources and scope == "all":
        raise HTTPException(status_code=503, detail="Nenhuma integração está configurada.")
    results = await asyncio.gather(*sources.values(), return_exceptions=True)
    devices: list[dict] = []
    errors = {}
    for provider, result in zip(sources, results, strict=True):
        if isinstance(result, Exception):
            if provider == "smartthings":
                errors[provider] = _smartthings_failure(result)
            elif provider == "ewelink":
                errors[provider] = "Não foi possível consultar o eWeLink."
            else:
                errors[provider] = "Não foi possível consultar a integração Elgin."
        else:
            devices.extend(result["devices"])
    headers = {}
    if errors.get("smartthings") == SMARTTHINGS_PLAN:
        headers["X-SmartThings-Plan"] = "blocked"
    if errors.get("smartthings") == SMARTTHINGS_REJECTED and _smartthings_oauth_manager().configured:
        headers["X-SmartThings-Reconnect"] = "1"
    if not devices and errors:
        raise HTTPException(status_code=502, detail=" ".join(errors.values()), headers=headers)
    response.headers.update(headers)
    return {
        "login": "ok", "devices": await asyncio.to_thread(_prepare_device_states, devices),
        "provider_errors": errors,
        "read_only": settings.read_only,
    }


@app.put("/api/devices/{device_id:path}/preferences", dependencies=[Depends(require_api_token)])
async def update_device_preferences(
    device_id: str, request: DevicePreferencesRequest
) -> dict[str, object]:
    activity_store.set_device_alias(device_id, request.alias)
    return {"device_id": device_id, "alias": request.alias}


@app.post("/api/cloud/power", dependencies=[Depends(require_api_token)])
async def cloud_power(request: PowerRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    try:
        async with write_lock:
            result = await _set_power_by_provider(request.device_id, request.value)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="A integração não concluiu o comando de energia.") from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested state")
    activity_store.record_event(
        request.device_id,
        activity_store.list_device_aliases().get(
            request.device_id, result["device"]["name"]
        ),
        "command",
        ("Luz ligada" if request.value else "Luz desligada")
        if result["device"].get("category") == "light"
        else ("Aparelho ligado" if request.value else "Aparelho desligado"),
        {"power": request.value},
    )
    return _public_command(result)


@app.post("/api/cloud/climate", dependencies=[Depends(require_api_token)])
async def cloud_climate(request: ClimateRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    try:
        async with write_lock:
            if _is_smartthings(request.device_id):
                result = await _smartthings_client().set_climate_confirmed(
                    request.device_id.removeprefix("smartthings:"),
                    temperature=request.temperature, mode=request.mode, fan=request.fan,
                    oscillation=request.oscillation, heating_temperature=request.heating_temperature,
                )
            else:
                if request.oscillation is not None:
                    raise ValueError("Use the AUX vertical and horizontal swing controls")
                if request.heating_temperature is not None:
                    raise ValueError("Use the AUX temperature control for both cooling and heating")
                username, password = require_cloud_credentials()
                result = await _aux_client().set_climate_confirmed(
                    username, password, endpoint_id=request.device_id,
                    temperature=request.temperature, mode=request.mode, fan=request.fan,
                )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="A integração não aplicou os ajustes de clima.") from exc
    if not result["confirmed"]:
        raise HTTPException(
            status_code=504, detail="device did not confirm requested climate state"
        )
    changes = request.model_dump(exclude={"device_id"}, exclude_none=True)
    activity_store.record_event(
        request.device_id,
        result["device"]["name"],
        "command",
        "Ajustes de clima aplicados",
        changes,
    )
    return _public_command(result)


@app.post("/api/cloud/light-level", dependencies=[Depends(require_api_token)])
async def cloud_light_level(request: LightLevelRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    if not _is_smartthings(request.device_id):
        raise HTTPException(status_code=422, detail="level control requires a dimmable light")
    try:
        async with write_lock:
            result = await _smartthings_client().set_level_confirmed(
                request.device_id.removeprefix("smartthings:"), request.value,
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="O SmartThings não aplicou o ajuste de brilho.") from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested level")
    activity_store.record_event(
        request.device_id, result["device"]["name"], "command",
        f"Brilho ajustado para {request.value}%", {"level": request.value},
    )
    return _public_command(result)


@app.post("/api/cloud/feature", dependencies=[Depends(require_api_token)])
async def cloud_feature(request: FeatureRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    is_smartthings = _is_smartthings(request.device_id)
    if is_smartthings and request.feature != "display":
        raise HTTPException(
            status_code=422,
            detail="Este recurso avançado ainda não está disponível para o aparelho Samsung",
        )
    try:
        async with write_lock:
            if is_smartthings:
                result = await _smartthings_client().set_display_confirmed(
                    request.device_id.removeprefix("smartthings:"), request.value,
                )
            else:
                username, password = require_cloud_credentials()
                result = await _aux_client().set_feature_confirmed(
                    username, password, endpoint_id=request.device_id,
                    feature=request.feature, value=request.value,
                )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="A integração não alterou a função solicitada.") from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested feature")
    activity_store.record_event(
        request.device_id,
        result["device"]["name"],
        "command",
        ("Visor aceso" if request.value else "Visor apagado")
        if request.feature == "display"
        else f"{request.feature} {'ativado' if request.value else 'desativado'}",
        {"feature": request.feature, "value": request.value},
    )
    return _public_command(result)


@app.get("/api/history", dependencies=[Depends(require_api_token)])
async def activity_history(
    device_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    return {"events": activity_store.list_events(device_id, limit)}


@app.get("/api/timers", dependencies=[Depends(require_api_token)])
async def list_timers(device_id: str | None = Query(default=None)) -> dict[str, object]:
    return {
        "timers": activity_store.list_timers(device_id),
        "reliability": "requires_continuously_running_server",
    }


@app.post("/api/timers", dependencies=[Depends(require_api_token)])
async def create_timer(request: TimerRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    if len(timer_tasks) >= MAX_PENDING_TIMERS:
        raise HTTPException(status_code=409, detail="O painel atingiu o limite de timers ativos.")
    execute_at = datetime.now(timezone.utc) + timedelta(minutes=request.delay_minutes)
    timer = activity_store.create_timer(
        request.device_id, request.device_name, request.action, execute_at
    )
    activity_store.record_event(
        request.device_id,
        request.device_name,
        "timer",
        f"Timer criado para {'ligar' if request.action else 'desligar'}",
        {
            "timer_id": timer["id"],
            "execute_at": timer["execute_at"],
            "action": request.action,
        },
    )
    _arm_timer(timer)
    return {"timer": timer, "reliability": "requires_continuously_running_server"}


@app.delete("/api/timers/{timer_id}", dependencies=[Depends(require_api_token)])
async def cancel_timer(timer_id: str) -> dict[str, object]:
    timer = activity_store.get_timer(timer_id)
    if not timer:
        raise HTTPException(status_code=404, detail="timer not found")
    if timer["status"] == "running":
        raise HTTPException(status_code=409, detail="O timer já está enviando o comando.")
    if timer["status"] != "pending":
        raise HTTPException(status_code=409, detail="timer is no longer active")
    task = timer_tasks.pop(timer_id, None)
    if task:
        task.cancel()
    activity_store.update_timer(timer_id, "cancelled")
    activity_store.record_event(
        timer["device_id"],
        timer["device_name"],
        "timer",
        "Timer cancelado",
        {"timer_id": timer_id},
    )
    return {"cancelled": True, "timer_id": timer_id}
