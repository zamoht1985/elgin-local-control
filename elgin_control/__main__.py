from __future__ import annotations

import argparse
import asyncio
import json

from .config import Settings
from .diagnostics import diagnose


def _print_human(data: dict[str, object]) -> None:
    print("Device diagnostic")
    print(f"IP                   {data['ip']}")
    print(f"MAC                  {data.get('mac') or 'UNKNOWN'}")
    for label, key in (
        ("Reachability", "reachable"),
        ("ARP", "arp"),
        ("Broadlink hello", "broadlink_hello"),
        ("Authentication", "broadlink_auth"),
    ):
        step = data[key]
        print(f"{label:<20} {str(step['status']).upper():<12} {step['detail']}")
    for port, step in data["udp_discovery"].items():
        print(f"UDP/{port:<16} {str(step['status']).upper():<12} {step['detail']}")
    open_tcp = [port for port, step in data["tcp_ports"].items() if step["status"] == "ok"]
    print(f"Open TCP ports       {', '.join(map(str, open_tcp)) or 'none detected'}")
    print(f"Read-only            {data['read_only']}")
    print(f"Recommendation       {data['recommendation']}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="elgin-control")
    sub = parser.add_subparsers(dest="command", required=True)
    diag = sub.add_parser("diagnose", help="run read-only network diagnostics")
    diag.add_argument("ip")
    diag.add_argument("--mac")
    diag.add_argument("--timeout", type=float, default=None)
    diag.add_argument("--json", action="store_true")
    cloud = sub.add_parser(
        "cloud-discover", help="log in and list AUX Cloud devices (read-only)"
    )
    cloud.add_argument("--json", action="store_true")
    cloud_state = sub.add_parser(
        "cloud-state", help="read current AUX Cloud device state"
    )
    cloud_state.add_argument("--json", action="store_true")
    cloud_power = sub.add_parser(
        "cloud-power", help="set power and confirm with a fresh device read"
    )
    cloud_power.add_argument("value", choices=("on", "off"))
    cloud_power.add_argument("--device-id")
    cloud_power.add_argument(
        "--confirm-write",
        action="store_true",
        help="required acknowledgement that this changes the physical appliance",
    )
    cloud_set = sub.add_parser(
        "cloud-set", help="set temperature/mode/fan and confirm with a fresh read"
    )
    cloud_set.add_argument("--temperature", type=float)
    cloud_set.add_argument("--device-id")
    cloud_set.add_argument("--mode", choices=("auto", "cool", "dry", "fan", "heat"))
    cloud_set.add_argument(
        "--fan", choices=("auto", "low", "medium", "high", "turbo", "mute")
    )
    cloud_set.add_argument("--confirm-write", action="store_true")
    serve = sub.add_parser("serve", help="start the local API")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    settings = Settings.from_env()

    if args.command == "diagnose":
        report = asyncio.run(
            diagnose(args.ip, mac=args.mac, timeout=args.timeout or settings.probe_timeout)
        ).to_dict()
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            _print_human(report)
        return

    if args.command == "cloud-discover":
        if not settings.cloud_username or not settings.cloud_password:
            parser.error("AUX_CLOUD_EMAIL and AUX_CLOUD_PASSWORD are required in .env")
        from .cloud import AuxCloudClient, AuxCloudError

        try:
            result = asyncio.run(
                AuxCloudClient(settings.cloud_region).discover(
                    settings.cloud_username, settings.cloud_password
                )
            )
        except AuxCloudError as exc:
            raise SystemExit(str(exc)) from None
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("AUX Cloud discovery")
            print("Login                OK")
            for family in result["families"]:
                print(f"Family               {family['family_name']}")
                for device in family["devices"]:
                    print(
                        f"Device               {device['name']} "
                        f"({device['endpoint_id']})"
                    )
                for device in family.get("shared_devices", []):
                    print(
                        f"Shared device        {device['name']} "
                        f"({device['endpoint_id']})"
                    )
        return

    if args.command == "cloud-state":
        if not settings.cloud_username or not settings.cloud_password:
            parser.error("AUX_CLOUD_EMAIL and AUX_CLOUD_PASSWORD are required in .env")
        from .cloud import AuxCloudClient, AuxCloudError

        try:
            result = asyncio.run(
                AuxCloudClient(settings.cloud_region).read_all_states(
                    settings.cloud_username, settings.cloud_password
                )
            )
        except AuxCloudError as exc:
            raise SystemExit(str(exc)) from None
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("AUX Cloud state")
            for item in result["devices"]:
                state = item["state"]
                print(f"Device               {item['device']['name']}")
                print(f"Power                {'on' if state['power'] else 'off'}")
                print(f"Target temperature   {state['target_temperature']}")
                print(f"Room temperature     {state['room_temperature']}")
                print(f"Mode                 {state['mode']}")
                print(f"Fan                  {state['fan_mode']}")
        return

    if args.command == "cloud-power":
        if settings.read_only:
            raise SystemExit("write blocked: set READ_ONLY=false in .env first")
        if not args.confirm_write:
            raise SystemExit("write blocked: --confirm-write is required")
        if not settings.cloud_username or not settings.cloud_password:
            parser.error("AUX_CLOUD_EMAIL and AUX_CLOUD_PASSWORD are required in .env")
        from .cloud import AuxCloudClient, AuxCloudError

        requested = args.value == "on"
        try:
            result = asyncio.run(
                AuxCloudClient(settings.cloud_region).set_power_confirmed(
                    settings.cloud_username,
                    settings.cloud_password,
                    requested,
                    endpoint_id=args.device_id,
                )
            )
        except AuxCloudError as exc:
            raise SystemExit(str(exc)) from None
        print(f"Device               {result['device']['name']}")
        print(f"Requested power      {args.value}")
        print(f"Previous power       {'on' if result['before']['power'] else 'off'}")
        print(f"Effective power      {'on' if result['after']['power'] else 'off'}")
        print(f"Confirmed            {result['confirmed']}")
        if not result["confirmed"]:
            raise SystemExit(2)
        return

    if args.command == "cloud-set":
        if settings.read_only:
            raise SystemExit("write blocked: set READ_ONLY=false in .env first")
        if not args.confirm_write:
            raise SystemExit("write blocked: --confirm-write is required")
        if not settings.cloud_username or not settings.cloud_password:
            parser.error("AUX_CLOUD_EMAIL and AUX_CLOUD_PASSWORD are required in .env")
        from .cloud import AuxCloudClient, AuxCloudError

        try:
            result = asyncio.run(
                AuxCloudClient(settings.cloud_region).set_climate_confirmed(
                    settings.cloud_username,
                    settings.cloud_password,
                    endpoint_id=args.device_id,
                    temperature=args.temperature,
                    mode=args.mode,
                    fan=args.fan,
                )
            )
        except (AuxCloudError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        print(f"Device               {result['device']['name']}")
        print(f"Before               {result['before']}")
        print(f"After                {result['after']}")
        print(f"Confirmed            {result['confirmed']}")
        if not result["confirmed"]:
            raise SystemExit(2)
        return

    import uvicorn

    uvicorn.run(
        "elgin_control.api:app",
        host=args.host or settings.bind,
        port=args.port or settings.port,
    )


if __name__ == "__main__":
    main()
