"""SmartThings REST integration for air conditioners and eWeLink switches."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

API_BASE_URL = "https://api.smartthings.com/v1"
DEVICE_PREFIX = "smartthings:"
AC_DISPLAY_CAPABILITY = "samsungce.airConditionerLighting"
MODE_ALIASES = {"fanOnly": "fan"}
FAN_ALIASES = {"quiet": "mute"}
MODE_CONTROLS = {
    "mode": ("airConditionerMode", "airConditionerMode", "AcModes", "setAirConditionerMode", MODE_ALIASES),
    "fan_mode": ("airConditionerFanMode", "fanMode", "AcFanModes", "setFanMode", FAN_ALIASES),
    "oscillation": ("fanOscillationMode", "fanOscillationMode", "FanOscillationModes", "setFanOscillationMode", {}),
}


class SmartThingsError(RuntimeError):
    pass


class SmartThingsUnauthorized(SmartThingsError):
    pass


class SmartThingsHTTPError(SmartThingsError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"SmartThings HTTP {status}")


@dataclass(slots=True)
class SmartThingsDevice:
    device_id: str
    name: str
    model: str | None
    category: str
    capabilities: set[str]
    raw: dict[str, Any]

    def public_dict(self) -> dict[str, Any]:
        return {
            "endpoint_id": f"{DEVICE_PREFIX}{self.device_id}",
            "name": self.name,
            "product_id": self.model,
            "mac": None,
            "provider": "smartthings",
            "category": self.category,
        }


def _attribute(status: dict[str, Any], capability: str, attribute: str) -> Any:
    value = status.get("components", {}).get("main", {}).get(capability, {}).get(attribute)
    return value.get("value") if isinstance(value, dict) else None


def _unit(status: dict[str, Any], capability: str, attribute: str) -> str | None:
    value = status.get("components", {}).get("main", {}).get(capability, {}).get(attribute)
    return value.get("unit") if isinstance(value, dict) else None


def _power(status: dict[str, Any]) -> bool | None:
    value = _attribute(status, "switch", "switch")
    return {"on": True, "off": False}.get(value) if isinstance(value, str) else None


def _mode_options(
    status: dict[str, Any], control: str
) -> tuple[dict[str, str], list[str]]:
    capability, attribute, suffix, _, aliases = MODE_CONTROLS[control]
    available = _attribute(status, capability, f"available{suffix}")
    supported = _attribute(status, capability, f"supported{suffix}")
    current = _attribute(status, capability, attribute)
    options: dict[str, str] = {}
    for values in (supported, available):
        if isinstance(values, list):
            for value in values:
                if isinstance(value, str) and value:
                    options.setdefault(aliases.get(value, value), value)
    if not options and isinstance(current, str) and current:
        options[aliases.get(current, current)] = current
    if not isinstance(available, list):
        return options, list(options)
    return options, [
        aliases.get(value, value) for value in available
        if isinstance(value, str) and value
    ]


def _celsius(value: Any, unit: str | None) -> Any:
    if not isinstance(value, (int, float)):
        return value
    if unit and unit.upper() in {"F", "°F"}:
        return round((value - 32) * 5 / 9, 1)
    return value


class SmartThingsClient:
    def __init__(
        self,
        token: str | None = None,
        timeout: float = 12.0,
        token_provider: Callable[[bool], Awaitable[str]] | None = None,
        *,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        if not token and not token_provider:
            raise ValueError("SmartThings token is required")
        self.token = token
        self.token_provider = token_provider
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.session = session
        self._refresh_lock = asyncio.Lock()

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        token = await self.token_provider(False) if self.token_provider else self.token
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            context = nullcontext(self.session) if self.session else aiohttp.ClientSession()
            async with context as session:
                async with session.request(
                    method, f"{API_BASE_URL}{path}", headers=headers, json=body,
                    timeout=self.timeout, allow_redirects=False,
                ) as response:
                    try:
                        data = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        data = None
                    response_status = response.status
                    if response_status >= 300 and response_status != 401:
                        raise SmartThingsHTTPError(response_status)
                    if response_status != 401:
                        if not isinstance(data, dict):
                            raise SmartThingsError("invalid SmartThings response")
                        return data
            if self.token_provider and attempt == 0:
                async with self._refresh_lock:
                    current = await self.token_provider(False)
                    token = await self.token_provider(True) if current == token else current
        raise SmartThingsUnauthorized("SmartThings authorization expired")

    async def list_controllable_devices(self) -> list[SmartThingsDevice]:
        result = await self._request("GET", "/devices")
        devices: list[SmartThingsDevice] = []
        for item in result.get("items") or []:
            if not isinstance(item, dict) or not item.get("deviceId"):
                continue
            components = [c for c in item.get("components") or [] if isinstance(c, dict)]
            capabilities = {
                capability.get("id")
                for component in components
                for capability in component.get("capabilities") or []
                if isinstance(capability, dict)
            }
            is_air = bool(capabilities.intersection(
                {"airConditionerMode", "thermostatCoolingSetpoint"}
            ))
            categories = {
                category.get("name")
                for component in components
                for category in component.get("categories") or []
                if isinstance(category, dict)
            }
            identity = " ".join(
                str(item.get(key) or "")
                for key in ("manufacturerName", "deviceManufacturerCode", "name", "type")
            ).lower()
            is_switch = "switch" in capabilities and (
                bool(categories.intersection({"Light", "Switch", "Outlet"}))
                or "ewelink" in identity
                or "sonoff" in identity
            )
            if not (is_air or is_switch):
                continue
            devices.append(
                SmartThingsDevice(
                    device_id=str(item["deviceId"]),
                    name=str(item.get("label") or item.get("name") or "SmartThings device"),
                    model=item.get("deviceManufacturerCode") or item.get("type"),
                    category="air_conditioner" if is_air else "light",
                    capabilities={str(value) for value in capabilities if value},
                    raw=item,
                )
            )
        return devices

    async def list_air_conditioners(self) -> list[SmartThingsDevice]:
        return [
            device for device in await self.list_controllable_devices()
            if device.category == "air_conditioner"
        ]

    async def get_device_status(self, device_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/devices/{device_id}/status")

    @staticmethod
    def normalize_ac_state(status: dict[str, Any]) -> dict[str, Any]:
        target = _attribute(status, "thermostatCoolingSetpoint", "coolingSetpoint")
        target_unit = _unit(status, "thermostatCoolingSetpoint", "coolingSetpoint")
        heating = _attribute(status, "thermostatHeatingSetpoint", "heatingSetpoint")
        heating_unit = _unit(status, "thermostatHeatingSetpoint", "heatingSetpoint")
        room = _attribute(status, "temperatureMeasurement", "temperature")
        room_unit = _unit(status, "temperatureMeasurement", "temperature")
        lighting = _attribute(status, AC_DISPLAY_CAPABILITY, "lighting")
        display = lighting == "on" if lighting in ("on", "off") else None
        state = {
            "power": _power(status),
            "target_temperature": _celsius(target, target_unit),
            "heating_temperature": _celsius(heating, heating_unit),
            "room_temperature": _celsius(room, room_unit),
            "display": display,
            "supported_features": ["display"] if display is not None else [],
            "raw_state": status,
            "source": "smartthings",
            "category": "air_conditioner",
        }
        for control, (capability, attribute, _, _, aliases) in MODE_CONTROLS.items():
            current = _attribute(status, capability, attribute)
            options, available = _mode_options(status, control)
            state[control] = aliases.get(current, current) if isinstance(current, str) else None
            state[f"supported_{control}s"] = list(options)
            state[f"available_{control}s"] = available
        return state

    @staticmethod
    def normalize_switch_state(status: dict[str, Any]) -> dict[str, Any]:
        level = _attribute(status, "switchLevel", "level")
        return {
            "power": _power(status),
            "level": level if isinstance(level, (int, float)) else None,
            "source": "smartthings",
            "category": "light",
            "supported_features": ["level"] if level is not None else [],
            "raw_state": status,
        }

    @classmethod
    def normalize_device_state(
        cls, device: SmartThingsDevice, status: dict[str, Any]
    ) -> dict[str, Any]:
        if device.category == "air_conditioner":
            return cls.normalize_ac_state(status)
        return cls.normalize_switch_state(status)

    async def read_all_states(self, category: str | None = None) -> dict[str, Any]:
        devices = [
            device for device in await self.list_controllable_devices()
            if category is None or device.category == category
        ]
        slots = asyncio.Semaphore(4)

        async def read(device: SmartThingsDevice) -> dict[str, Any]:
            try:
                async with slots:
                    status = await self.get_device_status(device.device_id)
                return {"device": device.public_dict(), "state": self.normalize_device_state(device, status)}
            except (SmartThingsError, aiohttp.ClientError, TimeoutError) as exc:
                return {"device": device.public_dict(), "state": None, "error": str(exc)}

        return {"login": "ok", "devices": await asyncio.gather(*(read(device) for device in devices))}

    async def _commands(self, device_id: str, commands: list[dict[str, Any]]) -> None:
        result = await self._request(
            "POST", f"/devices/{device_id}/commands", {"commands": commands}
        )
        rejected = [
            item for item in result.get("results", []) if item.get("status") not in {"ACCEPTED", "COMPLETED"}
        ]
        if rejected:
            raise SmartThingsError("SmartThings rejected the device command")

    async def _confirmed_state(
        self, device: SmartThingsDevice, predicate: Any
    ) -> tuple[dict[str, Any], bool]:
        state: dict[str, Any] = {}
        for delay in (1.0, 1.5, 2.0):
            await asyncio.sleep(delay)
            state = self.normalize_device_state(
                device, await self.get_device_status(device.device_id)
            )
            if predicate(state):
                return state, True
        return state, False

    async def _device(self, device_id: str) -> SmartThingsDevice:
        for device in await self.list_controllable_devices():
            if device.device_id == device_id:
                return device
        raise SmartThingsError("Samsung device is not available")

    async def set_power_confirmed(self, device_id: str, value: bool) -> dict[str, Any]:
        device = await self._device(device_id)
        before = self.normalize_device_state(
            device, await self.get_device_status(device_id)
        )
        if before["power"] is None:
            raise ValueError("power control is unavailable on this device")
        await self._commands(
            device_id,
            [{"component": "main", "capability": "switch", "command": "on" if value else "off"}],
        )
        after, confirmed = await self._confirmed_state(
            device, lambda state: state["power"] is value
        )
        return {
            "device": device.public_dict(), "requested_power": value,
            "before": before, "after": after, "confirmed": confirmed,
        }

    async def set_display_confirmed(self, device_id: str, value: bool) -> dict[str, Any]:
        device = await self._device(device_id)
        if device.category != "air_conditioner":
            raise ValueError("O controle do visor requer um ar-condicionado.")
        before = self.normalize_ac_state(await self.get_device_status(device_id))
        if before["display"] is None:
            raise ValueError("O SmartThings não informou o estado do visor deste aparelho.")
        if before["display"] is value:
            after, confirmed = before, True
        else:
            await self._commands(device_id, [{
                "component": "main",
                "capability": AC_DISPLAY_CAPABILITY,
                "command": "on" if value else "off",
            }])
            after, confirmed = await self._confirmed_state(
                device, lambda state: state.get("display") is value,
            )
        return {
            "device": device.public_dict(), "feature": "display", "requested_value": value,
            "before": before, "after": after, "confirmed": confirmed,
        }

    async def set_level_confirmed(self, device_id: str, value: int) -> dict[str, Any]:
        device = await self._device(device_id)
        if device.category != "light":
            raise ValueError("level control requires a dimmable light")
        before = self.normalize_switch_state(await self.get_device_status(device_id))
        if "level" not in before["supported_features"]:
            raise ValueError("level control requires a dimmable light")
        await self._commands(device_id, [{
            "component": "main", "capability": "switchLevel",
            "command": "setLevel", "arguments": [value],
        }])
        after, confirmed = await self._confirmed_state(
            device,
            lambda state: (
                state["level"] == value and state["power"] is True
                if value else state["power"] is False
            ),
        )
        return {"device": device.public_dict(), "before": before, "after": after, "confirmed": confirmed}

    async def set_climate_confirmed(
        self,
        device_id: str,
        *,
        temperature: float | None = None,
        heating_temperature: float | None = None,
        mode: str | None = None,
        fan: str | None = None,
        oscillation: str | None = None,
    ) -> dict[str, Any]:
        device = await self._device(device_id)
        if device.category != "air_conditioner":
            raise SmartThingsError("climate commands require an air conditioner")
        status = await self.get_device_status(device_id)
        before = self.normalize_ac_state(status)
        commands: list[dict[str, Any]] = []
        requested = {"mode": mode, "fan_mode": fan, "oscillation": oscillation}
        for control, value in requested.items():
            if value is None:
                continue
            capability, _, _, command, aliases = MODE_CONTROLS[control]
            normalized = aliases.get(value, value)
            options, available = _mode_options(status, control)
            if normalized not in available:
                raise ValueError(f"SmartThings option is unavailable: {value}")
            commands.append({"component": "main", "capability": capability, "command": command, "arguments": [options[normalized]]})
            requested[control] = normalized
        for value, state_field, kind in (
            (temperature, "target_temperature", "Cooling"),
            (heating_temperature, "heating_temperature", "Heating"),
        ):
            if value is None:
                continue
            if before[state_field] is None:
                raise ValueError(f"{kind} temperature control is unavailable on this device")
            capability = f"thermostat{kind}Setpoint"
            unit = _unit(status, capability, f"{kind.lower()}Setpoint")
            target = round(value * 9 / 5 + 32, 1) if unit and unit.upper() in {"F", "°F"} else value
            commands.append({
                "component": "main", "capability": capability,
                "command": f"set{kind}Setpoint", "arguments": [target],
            })
            requested[state_field] = value
        if not commands:
            raise ValueError("at least one climate value is required")
        await self._commands(device_id, commands)

        def matches(state: dict[str, Any]) -> bool:
            return all(
                value is None or state[control] == value for control, value in requested.items()
            )

        after, confirmed = await self._confirmed_state(device, matches)
        return {
            "device": device.public_dict(),
            "requested": {
                "temperature": temperature, "heating_temperature": heating_temperature,
                "mode": mode, "fan": fan, "oscillation": oscillation,
            },
            "before": before, "after": after, "confirmed": confirmed,
        }
