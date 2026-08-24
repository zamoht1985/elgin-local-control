import asyncio

from elgin_control.smartthings import SmartThingsClient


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
