"""SmartThings REST integration for Samsung air conditioners."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import aiohttp

API_BASE_URL = "https://api.smartthings.com/v1"
DEVICE_PREFIX = "smartthings:"


class SmartThingsError(RuntimeError):
    pass


@dataclass(slots=True)
class SmartThingsDevice:
    device_id: str
    name: str
    model: str | None
    raw: dict[str, Any]

    def public_dict(self) -> dict[str, Any]:
        return {
            "endpoint_id": f"{DEVICE_PREFIX}{self.device_id}",
            "name": self.name,
            "product_id": self.model,
            "mac": None,
            "provider": "smartthings",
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
    def __init__(self, token: str, timeout: float = 12.0) -> None:
        if not token:
            raise ValueError("SmartThings token is required")
        self.token = token
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            async with session.request(
                method, f"{API_BASE_URL}{path}", headers=headers, json=body
            ) as response:
                data = await response.json(content_type=None)
                if response.status >= 400:
                    message = data.get("message") if isinstance(data, dict) else None
                    raise SmartThingsError(message or f"SmartThings HTTP {response.status}")
                if not isinstance(data, dict):
                    raise SmartThingsError("invalid SmartThings response")
                return data

    async def list_air_conditioners(self) -> list[SmartThingsDevice]:
        result = await self._request("GET", "/devices")
        devices: list[SmartThingsDevice] = []
        for item in result.get("items", []):
            capabilities = {
                capability.get("id")
                for component in item.get("components", [])
                for capability in component.get("capabilities", [])
            }
            if not capabilities.intersection(
                {"airConditionerMode", "thermostatCoolingSetpoint"}
            ):
                continue
            devices.append(
                SmartThingsDevice(
                    device_id=str(item["deviceId"]),
                    name=str(item.get("label") or item.get("name") or "Samsung AC"),
                    model=item.get("deviceManufacturerCode") or item.get("type"),
                    raw=item,
                )
            )
        return devices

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
        }

    async def read_all_states(self) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for device in await self.list_air_conditioners():
            try:
                status = await self.get_device_status(device.device_id)
                results.append(
                    {"device": device.public_dict(), "state": self.normalize_ac_state(status)}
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
        self, device_id: str, predicate: Any
    ) -> tuple[dict[str, Any], bool]:
        state: dict[str, Any] = {}
        for delay in (1.0, 1.5, 2.0):
            await asyncio.sleep(delay)
            state = self.normalize_ac_state(await self.get_device_status(device_id))
            if predicate(state):
                return state, True
        return state, False

    async def _device(self, device_id: str) -> SmartThingsDevice:
        for device in await self.list_air_conditioners():
            if device.device_id == device_id:
                return device
        raise SmartThingsError("Samsung device is not available")

    async def set_power_confirmed(self, device_id: str, value: bool) -> dict[str, Any]:
        device = await self._device(device_id)
        before = self.normalize_ac_state(await self.get_device_status(device_id))
        await self._commands(
            device_id,
            [{"component": "main", "capability": "switch", "command": "on" if value else "off"}],
        )
        after, confirmed = await self._confirmed_state(
            device_id, lambda state: state["power"] is value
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

        after, confirmed = await self._confirmed_state(device_id, matches)
        return {
            "device": device.public_dict(),
            "requested": {"temperature": temperature, "mode": mode, "fan": fan},
            "before": before, "after": after, "confirmed": confirmed,
        }
