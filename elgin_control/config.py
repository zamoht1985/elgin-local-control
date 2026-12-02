from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ALWAYSDATA_ORIGIN = "https://controlecasa.alwaysdata.net"

def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv(path: str | Path = ".env") -> None:
    """Load simple KEY=VALUE entries without overriding process variables."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


@dataclass(slots=True)
class Settings:
    read_only: bool = True
    bind: str = "0.0.0.0"
    port: int = 8000
    probe_timeout: float = 3.0
    public_origin: str = ALWAYSDATA_ORIGIN
    diagnostic_targets: tuple[str, ...] = ()
    cloud_region: str = "usa"
    cloud_username: str | None = None
    cloud_password: str | None = None
    api_token: str | None = None
    family_password: str | None = None
    smartthings_token: str | None = None
    smartthings_client_id: str | None = None
    smartthings_client_secret: str | None = None
    smartthings_redirect_uri: str | None = None
    smartthings_encryption_key: str | None = None
    data_path: Path = Path("data/elgin-control.db")

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            read_only=_bool_env("READ_ONLY", True),
            bind=os.getenv("ELGIN_BIND", "0.0.0.0"),
            port=int(os.getenv("ELGIN_PORT", "8000")),
            probe_timeout=float(os.getenv("ELGIN_PROBE_TIMEOUT", "3")),
            public_origin=os.getenv("ELGIN_PUBLIC_ORIGIN", ALWAYSDATA_ORIGIN).strip().rstrip("/"),
            diagnostic_targets=tuple(
                value.strip()
                for value in os.getenv("ELGIN_DIAGNOSTIC_TARGETS", "").split(",")
                if value.strip()
            ),
            cloud_region=os.getenv("AUX_CLOUD_REGION", "usa").lower(),
            cloud_username=os.getenv("AUX_CLOUD_EMAIL") or None,
            cloud_password=os.getenv("AUX_CLOUD_PASSWORD") or None,
            api_token=os.getenv("ELGIN_API_TOKEN") or None,
            family_password=os.getenv("ELGIN_FAMILY_PASSWORD") or None,
            smartthings_token=os.getenv("SMARTTHINGS_TOKEN") or None,
            smartthings_client_id=os.getenv("SMARTTHINGS_CLIENT_ID") or None,
            smartthings_client_secret=os.getenv("SMARTTHINGS_CLIENT_SECRET") or None,
            smartthings_redirect_uri=os.getenv("SMARTTHINGS_REDIRECT_URI") or None,
            smartthings_encryption_key=os.getenv("SMARTTHINGS_TOKEN_ENCRYPTION_KEY") or None,
            data_path=Path(os.getenv("ELGIN_DATA_PATH", "data/elgin-control.db")),
        )
