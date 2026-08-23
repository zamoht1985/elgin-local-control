from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class ProbeStatus(StrEnum):
    OK = "ok"
    TIMEOUT = "timeout"
    FAILED = "failed"
    NOT_TESTED = "not_tested"


@dataclass(slots=True)
class ProbeStep:
    status: ProbeStatus
    detail: str
    latency_ms: float | None = None


@dataclass(slots=True)
class DiagnosticReport:
    ip: str
    mac: str | None = None
    reachable: ProbeStep = field(
        default_factory=lambda: ProbeStep(ProbeStatus.NOT_TESTED, "not tested")
    )
    arp: ProbeStep = field(
        default_factory=lambda: ProbeStep(ProbeStatus.NOT_TESTED, "not tested")
    )
    broadlink_hello: ProbeStep = field(
        default_factory=lambda: ProbeStep(ProbeStatus.NOT_TESTED, "not tested")
    )
    broadlink_auth: ProbeStep = field(
        default_factory=lambda: ProbeStep(ProbeStatus.NOT_TESTED, "not tested")
    )
    udp_discovery: dict[int, ProbeStep] = field(default_factory=dict)
    tcp_ports: dict[int, ProbeStep] = field(default_factory=dict)
    read_only: bool = True
    observed_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    recommendation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
