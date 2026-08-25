"""SmartThings REST integration for air conditioners and eWeLink switches."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

API_BASE_URL = "https://api.smartthings.com/v1"
DEVICE_PREFIX = "smartthings:"


class SmartThingsError(RuntimeError):
    pass


class SmartThingsUnauthorized(SmartThingsError):
    pass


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


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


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
    ) -> None:
        if not token and not token_provider:
            raise ValueError("SmartThings token is required")
        self.token = token
        self.token_provider = token_provider
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        for attempt in range(2):
            token = (
                await self.token_provider(attempt > 0)
                if self.token_provider
                else self.token
            )
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.request(
                    method, f"{API_BASE_URL}{path}", headers=headers, json=body
                ) as response:
                    try:
                        data = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        data = None
                    if response.status == 401:
                        if self.token_provider and attempt == 0:
                            continue
                        raise SmartThingsUnauthorized("SmartThings authorization expired")
                    if response.status >= 400:
                        message = data.get("message") if isinstance(data, dict) else None
                        raise SmartThingsError(message or f"SmartThings HTTP {response.status}")
                    if not isinstance(data, dict):
                        raise SmartThingsError("invalid SmartThings response")
                    return data
        raise SmartThingsUnauthorized("SmartThings authorization expired")

    async def list_controllable_devices(self) -> list[SmartThingsDevice]:
        result = await self._request("GET", "/devices")
        devices: list[SmartThingsDevice] = []
        for item in result.get("items", []):
            capabilities = {
                capability.get("id")
                for component in item.get("components", [])
                for capability in component.get("capabilities", [])
            }
            is_air = bool(capabilities.intersection(
                {"airConditionerMode", "thermostatCoolingSetpoint"}
            ))
            categories = {
                category.get("name")
                for component in item.get("components", [])
                for category in component.get("categories", [])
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
        mode = _attribute(status, "airConditionerMode", "airConditionerMode")
        fan = _attribute(status, "airConditionerFanMode", "fanMode")
        mode_names = {"fanOnly": "fan", "aIComfort": "auto"}
        fan_names = {"quiet": "mute"}
        supported_modes = (
            _as_list(_attribute(status, "airConditionerMode", "supportedAcModes"))
            or _as_list(_attribute(status, "airConditionerMode", "availableAcModes"))
            or ["cool", "dry", "fanOnly", "auto"]
        )
        supported_fans = (
            _as_list(_attribute(status, "airConditionerFanMode", "supportedAcFanModes"))
            or _as_list(_attribute(status, "airConditionerFanMode", "availableAcFanModes"))
            or ["auto", "low", "medium", "high"]
        )
        target = _attribute(status, "thermostatCoolingSetpoint", "coolingSetpoint")
        target_unit = _unit(status, "thermostatCoolingSetpoint", "coolingSetpoint")
        room = _attribute(status, "temperatureMeasurement", "temperature")
        room_unit = _unit(status, "temperatureMeasurement", "temperature")
        return {
            "power": _attribute(status, "switch", "switch") == "on",
            "target_temperature": _celsius(target, target_unit),
            "room_temperature": _celsius(room, room_unit),
            "mode": mode_names.get(mode, mode),
            "fan_mode": fan_names.get(fan, fan),
            "supported_modes": [mode_names.get(item, item) for item in supported_modes],
            "supported_fan_modes": [fan_names.get(item, item) for item in supported_fans],
            "supported_features": [],
            "raw_state": status,
            "source": "smartthings",
            "category": "air_conditioner",
        }

    @staticmethod
    def normalize_switch_state(status: dict[str, Any]) -> dict[str, Any]:
        level = _attribute(status, "switchLevel", "level")
        return {
            "power": _attribute(status, "switch", "switch") == "on",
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

    async def read_all_states(self) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for device in await self.list_controllable_devices():
            try:
                status = await self.get_device_status(device.device_id)
                results.append(
                    {"device": device.public_dict(), "state": self.normalize_device_state(device, status)}
                )
            except (SmartThingsError, aiohttp.ClientError, TimeoutError) as exc:
                results.append({"device": device.public_dict(), "state": None, "error": str(exc)})
        return {"login": "ok", "devices": results}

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

    async def set_climate_confirmed(
        self,
        device_id: str,
        *,
        temperature: float | None = None,
        mode: str | None = None,
        fan: str | None = None,
    ) -> dict[str, Any]:
        device = await self._device(device_id)
        if device.category != "air_conditioner":
            raise SmartThingsError("climate commands require an air conditioner")
        before = self.normalize_ac_state(await self.get_device_status(device_id))
        commands: list[dict[str, Any]] = []
        if temperature is not None:
            commands.append({"component": "main", "capability": "thermostatCoolingSetpoint", "command": "setCoolingSetpoint", "arguments": [temperature]})
        if mode is not None:
            commands.append({"component": "main", "capability": "airConditionerMode", "command": "setAirConditionerMode", "arguments": [{"fan": "fanOnly"}.get(mode, mode)]})
        if fan is not None:
            commands.append({"component": "main", "capability": "airConditionerFanMode", "command": "setFanMode", "arguments": [{"mute": "quiet"}.get(fan, fan)]})
        if not commands:
            raise ValueError("at least one climate value is required")
        await self._commands(device_id, commands)

        def matches(state: dict[str, Any]) -> bool:
            return all((
                temperature is None or state["target_temperature"] == temperature,
                mode is None or state["mode"] == mode,
                fan is None or state["fan_mode"] == fan,
            ))

        after, confirmed = await self._confirmed_state(device, matches)
        return {
            "device": device.public_dict(),
            "requested": {"temperature": temperature, "mode": mode, "fan": fan},
            "before": before, "after": after, "confirmed": confirmed,
        }
