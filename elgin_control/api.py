from __future__ import annotations

import hmac
from importlib import resources

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import __version__
from .config import Settings
from .diagnostics import diagnose

settings = Settings.from_env()
app = FastAPI(title="Elgin Local Control", version=__version__)
bearer = HTTPBearer(auto_error=False)


def require_api_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> None:
    if not settings.api_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ELGIN_API_TOKEN is not configured",
        )
    supplied = credentials.credentials if credentials else ""
    if not hmac.compare_digest(supplied, settings.api_token):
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
    value: bool


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def control_panel() -> str:
    return resources.files("elgin_control").joinpath("static/index.html").read_text(
        encoding="utf-8"
    )


@app.get("/api/health")
async def health() -> dict[str, object]:
    return {"status": "ok", "version": __version__, "read_only": settings.read_only}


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
        result = await AuxCloudClient(settings.cloud_region).set_power_confirmed(
            username, password, request.value
        )
    except AuxCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result["confirmed"]:
        raise HTTPException(status_code=504, detail="device did not confirm requested state")
    return result
