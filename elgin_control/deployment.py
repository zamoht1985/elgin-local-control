"""Identify completed wheel installations and check the running AlwaysData service."""

from __future__ import annotations

import json
import sysconfig
from hashlib import sha256
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def installation_id() -> str | None:
    site_packages = Path(sysconfig.get_path("purelib"))
    for record in site_packages.glob("elgin_local_control-*.dist-info/RECORD"):
        try:
            metadata = record.stat()
        except FileNotFoundError:
            continue
        # pip places RECORD after the wheel's files and metadata. Its identity
        # changes even when pip reinstalls the same package version.
        identity = f"{record.name}:{metadata.st_ino}:{metadata.st_mtime_ns}"
        return sha256(identity.encode()).hexdigest()[:24]
    return None


def alwaysdata_service_is_current() -> bool:
    installed = installation_id()
    if installed is None:
        # pip may have removed the previous record but not completed the install.
        return True

    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open("http://[::1]:8300/api/health", timeout=3) as response:
            running = json.load(response)
    except (OSError, ValueError):
        return False
    return isinstance(running, dict) and (
        running.get("status") == "ok" and running.get("deployment") == installed
    )


if __name__ == "__main__":
    raise SystemExit(0 if alwaysdata_service_is_current() else 1)
