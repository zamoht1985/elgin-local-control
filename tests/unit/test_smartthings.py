import asyncio
from unittest.mock import AsyncMock

import pytest

from elgin_control.smartthings import SmartThingsClient, SmartThingsDevice


def _status() -> dict:
    return {
        "components": {
            "main": {
                "switch": {"switch": {"value": "on"}},
                "temperatureMeasurement": {
                    "temperature": {"value": 75.2, "unit": "F"}
                },
                "thermostatCoolingSetpoint": {
                    "coolingSetpoint": {"value": 23, "unit": "C"}
                },
                "airConditionerMode": {
                    "airConditionerMode": {"value": "fanOnly"},
                    "supportedAcModes": {"value": ["cool", "dry", "fanOnly"]},
                },
                "airConditionerFanMode": {
                    "fanMode": {"value": "quiet"},
                    "supportedAcFanModes": {"value": ["auto", "quiet", "windFree"]},
                },
            }
        }
    }


def test_normalize_samsung_air_conditioner_state() -> None:
    state = SmartThingsClient.normalize_ac_state(_status())

    assert state["power"] is True
    assert state["target_temperature"] == 23
    assert state["room_temperature"] == 24
    assert state["mode"] == "fan"
    assert state["fan_mode"] == "mute"
    assert state["supported_modes"] == ["cool", "dry", "fan"]
    assert state["supported_fan_modes"] == ["auto", "mute", "windFree"]
    assert state["source"] == "smartthings"
    assert state["display"] is None


@pytest.mark.parametrize(("before", "desired", "command"), [
    ("on", False, "off"), ("off", True, "on"),
])
def test_samsung_display_uses_its_own_capability(monkeypatch, before, desired, command) -> None:
    client = SmartThingsClient("test")
    device = SmartThingsDevice("ac", "Ar", None, "air_conditioner", set(), {})
    status = _status()
    status["components"]["main"]["samsungce.airConditionerLighting"] = {
        "lighting": {"value": before},
    }
    state = client.normalize_ac_state(status)
    assert state["supported_features"] == ["display"]
    assert state["display"] is not desired
    monkeypatch.setattr(client, "_device", AsyncMock(return_value=device))
    monkeypatch.setattr(client, "get_device_status", AsyncMock(return_value=status))
    monkeypatch.setattr(client, "_commands", AsyncMock())
    monkeypatch.setattr(client, "_confirmed_state", AsyncMock(
        return_value=({**state, "display": desired}, True)
    ))

    result = asyncio.run(client.set_display_confirmed("ac", desired))

    client._commands.assert_awaited_once_with("ac", [{
        "component": "main", "capability": "samsungce.airConditionerLighting", "command": command,
    }])
    predicate = client._confirmed_state.await_args.args[1]
    assert predicate(result["after"])
    assert not predicate(state)
    assert result["confirmed"] is True


def test_confirmed_samsung_commands_use_reported_modes_and_capabilities(monkeypatch) -> None:
    client = SmartThingsClient("test")
    device = SmartThingsDevice("ac", "Ar", None, "air_conditioner", set(), {})
    status = _status()
    main = status["components"]["main"]
    main["airConditionerMode"]["supportedAcModes"]["value"] += ["auto", "aIComfort"]
    main["airConditionerMode"]["availableAcModes"] = {"value": ["aIComfort", "cool"]}
    main["fanOscillationMode"] = {
        "fanOscillationMode": {"value": "vertical"},
        "supportedFanOscillationModes": {"value": ["vertical", "horizontal"]},
    }
    main["thermostatHeatingSetpoint"] = {"heatingSetpoint": {"value": 68, "unit": "F"}}
    state = client.normalize_ac_state(status)
    assert state["available_modes"] == ["aIComfort", "cool"]
    assert "auto" in state["supported_modes"]
    monkeypatch.setattr(client, "_device", AsyncMock(return_value=device))
    monkeypatch.setattr(client, "get_device_status", AsyncMock(return_value=status))
    monkeypatch.setattr(client, "_commands", AsyncMock())
    monkeypatch.setattr(client, "_confirmed_state", AsyncMock(
        return_value=({**state, "mode": "aIComfort", "oscillation": "horizontal"}, False)
    ))
    with pytest.raises(ValueError, match="unavailable"):
        asyncio.run(client.set_climate_confirmed("ac", mode="auto"))
    client._commands.assert_not_awaited()
    asyncio.run(client.set_climate_confirmed(
        "ac", mode="aIComfort", oscillation="horizontal", heating_temperature=22,
    ))
    commands = client._commands.await_args.args[1]
    assert [(entry["command"], entry["arguments"]) for entry in commands] == [
        ("setAirConditionerMode", ["aIComfort"]),
        ("setFanOscillationMode", ["horizontal"]),
        ("setHeatingSetpoint", [71.6]),
    ]
    predicate = client._confirmed_state.await_args.args[1]
    assert predicate({**state, "mode": "aIComfort", "oscillation": "horizontal", "heating_temperature": 22})
    assert not predicate(state)


def test_brightness_validates_capability_and_confirms_zero_as_off(monkeypatch) -> None:
    client = SmartThingsClient("test")
    device = SmartThingsDevice("lamp", "Luz", None, "light", set(), {})
    status = {"components": {"main": {"switch": {"switch": {"value": "on"}}}}}
    monkeypatch.setattr(client, "_device", AsyncMock(return_value=device))
    monkeypatch.setattr(client, "get_device_status", AsyncMock(return_value=status))
    monkeypatch.setattr(client, "_commands", AsyncMock())
    monkeypatch.setattr(client, "_confirmed_state", AsyncMock(return_value=({}, True)))
    with pytest.raises(ValueError, match="dimmable"):
        asyncio.run(client.set_level_confirmed("lamp", 0))
    client._commands.assert_not_awaited()
    status["components"]["main"]["switchLevel"] = {"level": {"value": 70}}
    asyncio.run(client.set_level_confirmed("lamp", 0))
    assert client._commands.await_args.args[1][0]["arguments"] == [0]
    predicate = client._confirmed_state.await_args.args[1]
    assert predicate({"level": 70, "power": False})
    assert not predicate({"level": 0, "power": None})


def test_discovery_prefixes_smartthings_device_id() -> None:
    class FakeClient(SmartThingsClient):
        async def _request(self, method, path, body=None):
            return {
                "items": [
                    {
                        "deviceId": "device-id",
                        "label": "HomeOffice",
                        "deviceManufacturerCode": "AR09",
                        "components": [
                            {"capabilities": [{"id": "airConditionerMode"}]}
                        ],
                    }
                ]
            }

    devices = asyncio.run(FakeClient("token").list_air_conditioners())

    assert devices[0].public_dict()["endpoint_id"] == "smartthings:device-id"
    assert devices[0].public_dict()["provider"] == "smartthings"
    assert devices[0].public_dict()["category"] == "air_conditioner"


def test_discovers_and_normalizes_ewelink_switch() -> None:
    class FakeClient(SmartThingsClient):
        async def _request(self, method, path, body=None):
            return {
                "items": [{
                    "deviceId": "light-id", "label": "Luz da sala",
                    "components": [{
                        "capabilities": [{"id": "switch"}],
                        "categories": [{"name": "Switch"}],
                    }],
                }]
            }

    device = asyncio.run(FakeClient("token").list_controllable_devices())[0]
    state = SmartThingsClient.normalize_switch_state({
        "components": {"main": {"switch": {"switch": {"value": "off"}}}}
    })

    assert device.public_dict()["category"] == "light"
    assert state["power"] is False
    assert state["category"] == "light"


def test_does_not_classify_television_as_light() -> None:
    class FakeClient(SmartThingsClient):
        async def _request(self, method, path, body=None):
            return {"items": [{
                "deviceId": "tv-id", "label": "TV",
                "components": [{
                    "capabilities": [{"id": "switch"}],
                    "categories": [{"name": "Television"}],
                }],
            }]}

    devices = asyncio.run(FakeClient("token").list_controllable_devices())

    assert devices == []
