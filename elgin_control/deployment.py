"""Identify completed wheel installations and reload on AlwaysData."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import sysconfig
from hashlib import sha256
from pathlib import Path

ALWAYSDATA_VENV = Path("/home/controlecasa/elgin-local-control/.venv")


def running_on_alwaysdata() -> bool:
    return Path(sys.prefix) == ALWAYSDATA_VENV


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


async def wait_for_deployment(active_installation: str | None) -> None:
    logger = logging.getLogger(__name__)
    while True:
        await asyncio.sleep(10)
        try:
            installed = await asyncio.to_thread(installation_id)
        except OSError:
            logger.warning("Unable to check the installed release", exc_info=True)
            continue
        # pip removes the old record before the new wheel is fully installed.
        if installed is not None and installed != active_installation:
            logger.info("New installation detected. Restarting under the AlwaysData supervisor.")
            os.kill(os.getpid(), signal.SIGTERM)
            return
