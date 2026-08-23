from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque
from hashlib import sha256
from importlib import resources
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, model_validator

from . import __version__
from .config import Settings
from .diagnostics import diagnose

settings = Settings.from_env()
app = FastAPI(title="Elgin Local Control", version=__version__)
bearer = HTTPBearer(auto_error=False)
SESSION_COOKIE = "elgin_session"
SESSION_SECONDS = 60 * 60 * 24 * 30
LOGIN_WINDOW_SECONDS = 60 * 15
LOGIN_MAX_FAILURES = 5
login_failures: dict[str, deque[float]] = defaultdict(deque)
write_lock = asyncio.Lock()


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
    mode: Literal["cool", "heat", "dry", "fan", "auto"] | None = None
    fan: Literal["auto", "low", "medium", "high", "turbo", "mute"] | None = None

    @model_validator(mode="after")
    def require_a_change(self) -> "ClimateRequest":
        if self.temperature is None and self.mode is None and self.fan is None:
            raise ValueError("at least one climate value is required")
        return self


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def control_panel() -> str:
    return resources.files("elgin_control").joinpath("static/index.html").read_text(
        encoding="utf-8"
    )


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
    from .cloud import AuxCloudClient, AuxCloudError

    username, password = require_cloud_credentials()
    try:
        return await AuxCloudClient(settings.cloud_region).discover(username, password)
    except AuxCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/cloud/state", dependencies=[Depends(require_api_token)])
async def cloud_state() -> dict[str, object]:
    from .cloud import AuxCloudClient, AuxCloudError

    username, password = require_cloud_credentials()
    try:
        return await AuxCloudClient(settings.cloud_region).read_all_states(
            username, password
        )
    except AuxCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/cloud/power", dependencies=[Depends(require_api_token)])
async def cloud_power(request: PowerRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    from .cloud import AuxCloudClient, AuxCloudError

    username, password = require_cloud_credentials()
    try:
        async with write_lock:
            result = await AuxCloudClient(settings.cloud_region).set_power_confirmed(
                username, password, request.value, endpoint_id=request.device_id
            )
    except AuxCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested state")
    return result


@app.post("/api/cloud/climate", dependencies=[Depends(require_api_token)])
async def cloud_climate(request: ClimateRequest) -> dict[str, object]:
    if settings.read_only:
        raise HTTPException(status_code=403, detail="server is in read-only mode")
    from .cloud import AuxCloudClient, AuxCloudError

    username, password = require_cloud_credentials()
    try:
        async with write_lock:
            result = await AuxCloudClient(settings.cloud_region).set_climate_confirmed(
                username,
                password,
                endpoint_id=request.device_id,
                temperature=request.temperature,
                mode=request.mode,
                fan=request.fan,
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AuxCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result["confirmed"]:
        raise HTTPException(
            status_code=504, detail="device did not confirm requested climate state"
        )
    return result
