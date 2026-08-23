from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import subprocess
import time
from collections.abc import Iterable

import broadlink

from .models import DiagnosticReport, ProbeStatus, ProbeStep

DISCOVERY_PORTS = (80, 15001, 2415)
COMMON_TCP_PORTS = (80, 443, 8080, 8888, 6666, 6668)


def validate_ip(value: str) -> str:
    return str(ipaddress.ip_address(value))


def _ping(ip: str, timeout: float) -> ProbeStep:
    started = time.monotonic()
    timeout_ms = max(250, int(timeout * 1000))
    proc = subprocess.run(
        ["ping", "-n", "1", "-w", str(timeout_ms), ip],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout + 2,
        check=False,
    )
    elapsed = (time.monotonic() - started) * 1000
    if proc.returncode == 0:
        return ProbeStep(ProbeStatus.OK, "ICMP reply received", elapsed)
    return ProbeStep(ProbeStatus.TIMEOUT, "no ICMP reply", elapsed)


def _arp_mac(ip: str) -> tuple[str | None, ProbeStep]:
    proc = subprocess.run(
        ["arp", "-a", ip], capture_output=True, text=True, errors="replace", check=False
    )
    match = re.search(
        rf"{re.escape(ip)}\s+([0-9a-fA-F]{{2}}(?:-[0-9a-fA-F]{{2}}){{5}})",
        proc.stdout,
    )
    if not match:
        return None, ProbeStep(ProbeStatus.FAILED, "MAC not present in ARP cache")
    mac = match.group(1).replace("-", ":").lower()
    return mac, ProbeStep(ProbeStatus.OK, f"MAC learned from ARP: {mac}")


def _broadlink_hello(ip: str, timeout: float) -> tuple[object | None, ProbeStep]:
    started = time.monotonic()
    try:
        device = broadlink.hello(ip, timeout=max(1, int(timeout)))
        elapsed = (time.monotonic() - started) * 1000
        detail = f"type=0x{device.devtype:04x}, mac={device.mac.hex(':')}"
        return device, ProbeStep(ProbeStatus.OK, detail, elapsed)
    except broadlink.exceptions.NetworkTimeoutError:
        elapsed = (time.monotonic() - started) * 1000
        return None, ProbeStep(ProbeStatus.TIMEOUT, "no UDP/80 hello response", elapsed)
    except Exception as exc:
        elapsed = (time.monotonic() - started) * 1000
        return None, ProbeStep(ProbeStatus.FAILED, f"{type(exc).__name__}: {exc}", elapsed)


def _broadlink_auth(ip: str, mac: str, timeout: float) -> ProbeStep:
    started = time.monotonic()
    try:
        # 0x272A selects the classic packet implementation; AUTH itself is generic.
        device = broadlink.gendevice(0x272A, (ip, 80), bytes.fromhex(mac.replace(":", "")))
        device.timeout = max(1, int(timeout))
        authenticated = device.auth()
        elapsed = (time.monotonic() - started) * 1000
        if authenticated:
            return ProbeStep(ProbeStatus.OK, "classic Broadlink AUTH accepted", elapsed)
        return ProbeStep(ProbeStatus.FAILED, "AUTH response rejected", elapsed)
    except broadlink.exceptions.NetworkTimeoutError:
        elapsed = (time.monotonic() - started) * 1000
        return ProbeStep(ProbeStatus.TIMEOUT, "no classic AUTH response", elapsed)
    except Exception as exc:
        elapsed = (time.monotonic() - started) * 1000
        return ProbeStep(ProbeStatus.FAILED, f"{type(exc).__name__}: {exc}", elapsed)


def _discovery_packet(local_ip: str, local_port: int) -> bytes:
    # Broadlink's documented 48-byte discovery frame.
    packet = bytearray(48)
    now = time.localtime()
    packet[0x0C:0x0E] = now.tm_year.to_bytes(2, "little")
    packet[0x0E] = now.tm_sec
    packet[0x0F] = now.tm_min
    packet[0x10] = now.tm_hour
    packet[0x11] = now.tm_wday + 1
    packet[0x12] = now.tm_mday
    packet[0x13] = now.tm_mon
    packet[0x18:0x1C] = socket.inet_aton(local_ip)
    packet[0x1C:0x1E] = local_port.to_bytes(2, "little")
    packet[0x26] = 0x06
    checksum = (0xBEAF + sum(packet)) & 0xFFFF
    packet[0x20:0x22] = checksum.to_bytes(2, "little")
    return bytes(packet)


def _udp_probe(ip: str, port: int, timeout: float) -> ProbeStep:
    started = time.monotonic()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(timeout)
        local_ip = socket.gethostbyname(socket.gethostname())
        try:
            # Route-selected address is more reliable on machines with VPN adapters.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route_sock:
                route_sock.connect((ip, port))
                local_ip = route_sock.getsockname()[0]
        except OSError:
            pass
        sock.sendto(_discovery_packet(local_ip, sock.getsockname()[1]), (ip, port))
        try:
            data, address = sock.recvfrom(2048)
            elapsed = (time.monotonic() - started) * 1000
            return ProbeStep(
                ProbeStatus.OK,
                f"{len(data)}-byte response from {address[0]}:{address[1]}",
                elapsed,
            )
        except ConnectionResetError as exc:
            elapsed = (time.monotonic() - started) * 1000
            return ProbeStep(
                ProbeStatus.FAILED,
                f"UDP rejected by target/network (ICMP unreachable): {exc}",
                elapsed,
            )
        except TimeoutError:
            elapsed = (time.monotonic() - started) * 1000
            return ProbeStep(ProbeStatus.TIMEOUT, "datagram sent; no response", elapsed)


async def _tcp_probe(ip: str, port: int, timeout: float) -> tuple[int, ProbeStep]:
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
        writer.close()
        await writer.wait_closed()
        elapsed = (time.monotonic() - started) * 1000
        return port, ProbeStep(ProbeStatus.OK, "TCP connection accepted", elapsed)
    except asyncio.TimeoutError:
        elapsed = (time.monotonic() - started) * 1000
        return port, ProbeStep(ProbeStatus.TIMEOUT, "TCP connection timed out", elapsed)
    except OSError as exc:
        elapsed = (time.monotonic() - started) * 1000
        return port, ProbeStep(ProbeStatus.FAILED, f"TCP closed/unavailable: {exc}", elapsed)


async def diagnose(
    ip: str,
    *,
    mac: str | None = None,
    timeout: float = 3.0,
    tcp_ports: Iterable[int] = COMMON_TCP_PORTS,
) -> DiagnosticReport:
    ip = validate_ip(ip)
    report = DiagnosticReport(ip=ip, mac=mac, read_only=True)
    report.reachable = await asyncio.to_thread(_ping, ip, timeout)
    learned_mac, report.arp = await asyncio.to_thread(_arp_mac, ip)
    report.mac = mac or learned_mac

    _, report.broadlink_hello = await asyncio.to_thread(_broadlink_hello, ip, timeout)
    for port in DISCOVERY_PORTS:
        report.udp_discovery[port] = await asyncio.to_thread(_udp_probe, ip, port, timeout)

    if report.mac:
        report.broadlink_auth = await asyncio.to_thread(
            _broadlink_auth, ip, report.mac, timeout
        )
    else:
        report.broadlink_auth = ProbeStep(
            ProbeStatus.NOT_TESTED, "MAC required for direct AUTH"
        )

    tcp_results = await asyncio.gather(
        *(_tcp_probe(ip, port, timeout) for port in tcp_ports)
    )
    report.tcp_ports = dict(tcp_results)

    if report.broadlink_auth.status == ProbeStatus.OK:
        report.recommendation = "Proceed with read-only AUX state queries."
    elif report.reachable.status == ProbeStatus.OK:
        report.recommendation = (
            "Device is online but classic Broadlink LAN did not answer; identify firmware "
            "or use AUX Cloud account discovery as the next controlled test."
        )
    else:
        report.recommendation = "Verify IP, Wi-Fi isolation, and DHCP lease."
    return report
