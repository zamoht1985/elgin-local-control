from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib import resources
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, model_validator

from . import __version__
from .config import Settings
from .diagnostics import diagnose
from .history import ActivityStore

settings = Settings.from_env()
activity_store = ActivityStore(settings.data_path)
timer_tasks: dict[str, asyncio.Task[None]] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    for timer in activity_store.list_timers(pending_only=True):
        if timer["status"] == "running":
            activity_store.update_timer(timer["id"], "pending")
            timer["status"] = "pending"
        _arm_timer(timer)
    yield
    tasks = list(timer_tasks.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Elgin Local Control", version=__version__, lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)
SESSION_COOKIE = "elgin_session"
SESSION_SECONDS = 60 * 60 * 24 * 30
LOGIN_WINDOW_SECONDS = 60 * 15
LOGIN_MAX_FAILURES = 5
login_failures: dict[str, deque[float]] = defaultdict(deque)
write_lock = asyncio.Lock()
smartthings_refresh_lock = asyncio.Lock()


def _session_value(expires_at: int) -> str:
    if not settings.api_token:
        raise RuntimeError("ELGIN_API_TOKEN is not configured")
    payload = f"family:{expires_at}"
    signature = hmac.new(
        settings.api_token.encode(), payload.encode(), sha256
    ).hexdigest()
    return f"{expires_at}.{signature}"


def _valid_session(value: str | None) -> bool:
    if not value or not settings.api_token:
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
    token_valid = hmac.compare_digest(supplied, settings.api_token)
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
    password: str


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
        return SmartThingsClient(token_provider=oauth.access_token)
    if settings.smartthings_token:
        return SmartThingsClient(settings.smartthings_token)
    raise RuntimeError("SmartThings is not connected")


def _smartthings_available() -> bool:
    return bool(settings.smartthings_token) or _smartthings_oauth_manager().is_connected()


async def _set_power_by_provider(device_id: str, value: bool) -> dict[str, object]:
    if _is_smartthings(device_id):
        return await _smartthings_client().set_power_confirmed(
            device_id.removeprefix("smartthings:"), value
        )
    username, password = require_cloud_credentials()
    from .cloud import AuxCloudClient

    return await AuxCloudClient(settings.cloud_region).set_power_confirmed(
        username, password, value, endpoint_id=device_id
    )


async def _execute_timer(timer_id: str) -> None:
    timer = activity_store.get_timer(timer_id)
    if not timer or timer["status"] != "pending":
        return
    execute_at = datetime.fromisoformat(timer["execute_at"])
    delay = max(0.0, (execute_at - datetime.now(timezone.utc)).total_seconds())
    try:
        await asyncio.sleep(delay)
        timer = activity_store.get_timer(timer_id)
        if not timer or timer["status"] != "pending":
            return
        activity_store.update_timer(timer_id, "running")
        if settings.read_only:
            raise RuntimeError("server is in read-only mode")
        async with write_lock:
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
            activity_store.update_timer(timer_id, "pending")
        raise
    except Exception as exc:
        activity_store.update_timer(timer_id, "failed", str(exc))
        activity_store.record_event(
            timer["device_id"],
            timer["device_name"],
            "timer_error",
            "Falha ao executar timer",
            {"timer_id": timer_id, "error": str(exc)},
        )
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
async def health() -> dict[str, object]:
    return {"status": "ok", "version": __version__, "read_only": settings.read_only}


@app.get("/api/auth/session")
async def auth_session(request: Request) -> dict[str, bool]:
    return {"authenticated": _valid_session(request.cookies.get(SESSION_COOKIE))}


@app.post("/api/auth/login")
async def auth_login(request: Request, login: LoginRequest) -> Response:
    if not settings.family_password or not settings.api_token:
        raise HTTPException(status_code=503, detail="family login is not configured")

    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    failures = login_failures[client]
    while failures and now - failures[0] > LOGIN_WINDOW_SECONDS:
        failures.popleft()
    if len(failures) >= LOGIN_MAX_FAILURES:
        raise HTTPException(status_code=429, detail="too many login attempts; try later")
    if not hmac.compare_digest(login.password, settings.family_password):
        failures.append(now)
        raise HTTPException(status_code=401, detail="invalid password")

    failures.clear()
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


@app.get("/api/smartthings/oauth/start", dependencies=[Depends(require_api_token)])
async def smartthings_oauth_start() -> Response:
    try:
        return RedirectResponse(_smartthings_oauth_manager().authorization_url(), status_code=302)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/smartthings/oauth/callback")
async def smartthings_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> Response:
    if error:
        if not state:
            raise HTTPException(status_code=400, detail="Missing SmartThings OAuth state")
        try:
            _smartthings_oauth_manager().verify_state(state)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse("/?smartthings=denied", status_code=303)
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing SmartThings OAuth response")
    try:
        await _smartthings_oauth_manager().exchange_code(code, state)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return RedirectResponse("/?smartthings=connected", status_code=303)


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
    _smartthings_oauth_manager().disconnect()
    return {"disconnected": True}


@app.post("/api/devices/diagnose")
async def diagnose_device(
    ip: str = Query(...),
    mac: str | None = Query(default=None),
    _: None = Depends(require_api_token),
) -> dict[str, object]:
    try:
        result = await diagnose(ip, mac=mac, timeout=settings.probe_timeout)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result.to_dict()


@app.get("/api/cloud/devices", dependencies=[Depends(require_api_token)])
async def cloud_devices() -> dict[str, object]:
    devices: list[dict[str, object]] = []
    errors: dict[str, str] = {}
    if settings.cloud_username and settings.cloud_password:
        from .cloud import AuxCloudClient

        try:
            discovery = await AuxCloudClient(settings.cloud_region).discover(
                settings.cloud_username, settings.cloud_password
            )
            for family in discovery.get("families", []):
                devices.extend(family.get("devices", []))
                devices.extend(family.get("shared_devices", []))
        except Exception as exc:
            errors["aux_cloud"] = str(exc)
    if _smartthings_available():
        try:
            samsung = await _smartthings_client().list_controllable_devices()
            devices.extend(device.public_dict() for device in samsung)
        except Exception as exc:
            errors["smartthings"] = str(exc)
    return {"devices": devices, "provider_errors": errors}


@app.get("/api/cloud/state", dependencies=[Depends(require_api_token)])
async def cloud_state() -> dict[str, object]:
    devices: list[dict[str, object]] = []
    errors: dict[str, str] = {}
    if settings.cloud_username and settings.cloud_password:
        from .cloud import AuxCloudClient

        try:
            result = await AuxCloudClient(settings.cloud_region).read_all_states(
                settings.cloud_username, settings.cloud_password
            )
            devices.extend(result["devices"])
        except Exception as exc:
            errors["aux_cloud"] = str(exc)
    if _smartthings_available():
        try:
            result = await _smartthings_client().read_all_states()
            devices.extend(result["devices"])
        except Exception as exc:
            errors["smartthings"] = str(exc)
    if not devices and errors:
        raise HTTPException(status_code=502, detail="; ".join(errors.values()))
    aux_configured = bool(settings.cloud_username and settings.cloud_password)
    if not devices and not (aux_configured or _smartthings_available()):
        raise HTTPException(status_code=503, detail="No cloud provider is configured")
    aliases = activity_store.list_device_aliases()
    for item in devices:
        original_name = item["device"]["name"]
        alias = aliases.get(item["device"]["endpoint_id"])
        if alias:
            item["device"]["original_name"] = original_name
            item["device"]["name"] = alias
        if item.get("state"):
            activity_store.observe_state(
                item["device"]["endpoint_id"], item["device"]["name"], item["state"]
            )
    return {
        "login": "ok", "devices": devices, "provider_errors": errors,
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
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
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
    return result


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
                from .cloud import AuxCloudClient

                result = await AuxCloudClient(settings.cloud_region).set_climate_confirmed(
                    username, password, endpoint_id=request.device_id,
                    temperature=request.temperature, mode=request.mode, fan=request.fan,
                )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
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
    return result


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
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested level")
    activity_store.record_event(
        request.device_id, result["device"]["name"], "command",
        f"Brilho ajustado para {request.value}%", {"level": request.value},
    )
    return result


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
                from .cloud import AuxCloudClient

                username, password = require_cloud_credentials()
                result = await AuxCloudClient(settings.cloud_region).set_feature_confirmed(
                    username, password, endpoint_id=request.device_id,
                    feature=request.feature, value=request.value,
                )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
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
    return result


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
    if timer["status"] not in {"pending", "running"}:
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
