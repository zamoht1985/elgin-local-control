from __future__ import annotations

import json
import os
import sqlite3
import stat
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ActivityStore:
    """Small SQLite store for audit history and pending power timers."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._initialized = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            if os.name == "posix" and stat.S_IMODE(self.path.stat().st_mode) != 0o600:
                self.path.chmod(0o600)
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            with self._connect() as connection:
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        device_id TEXT NOT NULL,
                        device_name TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS events_device_created
                        ON events(device_id, created_at DESC);
                    CREATE TABLE IF NOT EXISTS snapshots (
                        device_id TEXT PRIMARY KEY,
                        device_name TEXT NOT NULL,
                        state TEXT NOT NULL,
                        observed_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS timers (
                        id TEXT PRIMARY KEY,
                        device_id TEXT NOT NULL,
                        device_name TEXT NOT NULL,
                        action INTEGER NOT NULL,
                        execute_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error TEXT
                    );
                    CREATE INDEX IF NOT EXISTS timers_status_execute
                        ON timers(status, execute_at);
                    CREATE TABLE IF NOT EXISTS device_preferences (
                        device_id TEXT PRIMARY KEY,
                        alias TEXT,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS oauth_tokens (
                        provider TEXT PRIMARY KEY,
                        encrypted_bundle TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
            self._initialized = True

    def get_oauth_bundle(self, provider: str) -> str | None:
        self._initialize()
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT encrypted_bundle FROM oauth_tokens WHERE provider=?", (provider,)
            ).fetchone()
        return str(row["encrypted_bundle"]) if row else None

    def set_oauth_bundle(self, provider: str, encrypted_bundle: str) -> None:
        """Replace a rotating token pair in one committed SQLite transaction."""
        self._initialize()
        with self._lock, self._connect() as connection:
            connection.execute(
                """INSERT INTO oauth_tokens(provider, encrypted_bundle, updated_at)
                   VALUES(?,?,?) ON CONFLICT(provider) DO UPDATE SET
                   encrypted_bundle=excluded.encrypted_bundle,
                   updated_at=excluded.updated_at""",
                (provider, encrypted_bundle, utc_now().isoformat()),
            )

    def delete_oauth_bundle(self, provider: str) -> None:
        self._initialize()
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM oauth_tokens WHERE provider=?", (provider,))

    def list_device_aliases(self) -> dict[str, str]:
        self._initialize()
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT device_id, alias FROM device_preferences WHERE alias IS NOT NULL"
            ).fetchall()
        return {str(row["device_id"]): str(row["alias"]) for row in rows}

    def set_device_alias(self, device_id: str, alias: str | None) -> None:
        self._initialize()
        with self._lock, self._connect() as connection:
            connection.execute(
                """INSERT INTO device_preferences(device_id, alias, updated_at)
                   VALUES(?,?,?) ON CONFLICT(device_id) DO UPDATE SET
                   alias=excluded.alias, updated_at=excluded.updated_at""",
                (device_id, alias, utc_now().isoformat()),
            )

    def record_event(
        self,
        device_id: str,
        device_name: str,
        kind: str,
        summary: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._initialize()
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO events(created_at, device_id, device_name, kind, summary, details) VALUES(?,?,?,?,?,?)",
                (
                    utc_now().isoformat(),
                    device_id,
                    device_name,
                    kind,
                    summary,
                    json.dumps(details or {}, ensure_ascii=False, separators=(",", ":")),
                ),
            )

    def observe_state(
        self, device_id: str, device_name: str, state: dict[str, Any]
    ) -> None:
        """Record meaningful changes seen during polling, including remote-control use."""
        self._initialize()
        tracked = {
            key: state.get(key)
            for key in (
                "power",
                "target_temperature",
                "heating_temperature",
                "room_temperature",
                "mode",
                "fan_mode",
                "oscillation",
                "level",
                "display",
                "sleep",
                "eco",
                "ionizer",
                "mildew",
                "self_clean",
                "vertical_swing",
                "horizontal_swing",
                "auxiliary_heat",
                "child_lock",
                "comfortable_wind",
            )
        }
        with self._lock, self._connect() as connection:
            previous_row = connection.execute(
                "SELECT device_name, state FROM snapshots WHERE device_id=?", (device_id,)
            ).fetchone()
            previous = json.loads(previous_row["state"]) if previous_row else None
            if previous == tracked and previous_row["device_name"] == device_name:
                return
            connection.execute(
                """INSERT INTO snapshots(device_id, device_name, state, observed_at)
                   VALUES(?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET
                   device_name=excluded.device_name, state=excluded.state,
                   observed_at=excluded.observed_at""",
                (
                    device_id,
                    device_name,
                    json.dumps(tracked, ensure_ascii=False, separators=(",", ":")),
                    utc_now().isoformat(),
                ),
            )
        if previous is None:
            self.record_event(
                device_id,
                device_name,
                "state",
                "Estado inicial registrado",
                tracked,
            )
            return
        changes = {
            key: {"before": previous.get(key), "after": value}
            for key, value in tracked.items()
            if previous.get(key) != value
        }
        if changes:
            if "power" in changes and tracked["power"] is not None:
                if state.get("category") == "light":
                    summary = "Luz ligada" if tracked["power"] else "Luz desligada"
                else:
                    summary = "Aparelho ligado" if tracked["power"] else "Aparelho desligado"
            elif "target_temperature" in changes and tracked["target_temperature"] is not None:
                summary = f"Temperatura alterada para {tracked['target_temperature']} °C"
            else:
                summary = "Estado do aparelho alterado"
            self.record_event(device_id, device_name, "state", summary, changes)

    def list_events(self, device_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        self._initialize()
        sql = "SELECT * FROM events"
        values: list[Any] = []
        if device_id:
            sql += " WHERE device_id=?"
            values.append(device_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        values.append(max(1, min(limit, 200)))
        with self._lock, self._connect() as connection:
            rows = connection.execute(sql, values).fetchall()
        return [
            {
                **dict(row),
                "details": json.loads(row["details"]),
            }
            for row in rows
        ]

    def create_timer(
        self, device_id: str, device_name: str, action: bool, execute_at: datetime
    ) -> dict[str, Any]:
        self._initialize()
        timer = {
            "id": uuid.uuid4().hex,
            "device_id": device_id,
            "device_name": device_name,
            "action": bool(action),
            "execute_at": execute_at.astimezone(timezone.utc).isoformat(),
            "created_at": utc_now().isoformat(),
            "status": "pending",
            "error": None,
        }
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO timers(id,device_id,device_name,action,execute_at,created_at,status,error) VALUES(?,?,?,?,?,?,?,?)",
                (
                    timer["id"],
                    timer["device_id"],
                    timer["device_name"],
                    int(timer["action"]),
                    timer["execute_at"],
                    timer["created_at"],
                    timer["status"],
                    None,
                ),
            )
        return timer

    def list_timers(
        self, device_id: str | None = None, *, pending_only: bool = False
    ) -> list[dict[str, Any]]:
        self._initialize()
        clauses: list[str] = []
        values: list[Any] = []
        if device_id:
            clauses.append("device_id=?")
            values.append(device_id)
        if pending_only:
            clauses.append("status IN ('pending','running')")
        sql = "SELECT * FROM timers"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY execute_at ASC"
        with self._lock, self._connect() as connection:
            rows = connection.execute(sql, values).fetchall()
        return [{**dict(row), "action": bool(row["action"])} for row in rows]

    def get_timer(self, timer_id: str) -> dict[str, Any] | None:
        self._initialize()
        with self._lock, self._connect() as connection:
            row = connection.execute("SELECT * FROM timers WHERE id=?", (timer_id,)).fetchone()
        return {**dict(row), "action": bool(row["action"])} if row else None

    def update_timer(self, timer_id: str, status: str, error: str | None = None) -> bool:
        self._initialize()
        with self._lock, self._connect() as connection:
            result = connection.execute(
                "UPDATE timers SET status=?, error=? WHERE id=?",
                (status, error, timer_id),
            )
        return result.rowcount > 0
