"""Minimal read-only AUX Cloud client.

Protocol flow adapted from maeek/ha-aux-cloud (MIT), copyright 2026 maeek.
See THIRD_PARTY_LICENSES.md. Credentials and session tokens are never logged.
"""

from __future__ import annotations

import asyncio
import hashlib
import base64
import json
import time
from dataclasses import dataclass
from contextlib import nullcontext
from typing import Any

import aiohttp
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

TIMESTAMP_TOKEN_ENCRYPT_KEY = "kdixkdqp54545^#*"
PASSWORD_ENCRYPT_KEY = "4969fj#k23#"
BODY_ENCRYPT_KEY = "xgx3d*fe3478$ukx"
AES_INITIAL_VECTOR = bytes(
    [234, 170, 170, 58, 187, 88, 98, 162, 25, 24, 181, 119, 29, 22, 21, 170]
)
LICENSE_ID = "3c015b249dd66ef0f11f9bef59ecd737"
COMPANY_ID = "48eb1b36cf0202ab2ef07b880ecda60d"
SDK_LICENSE = (
    "PAFbJJ3WbvDxH5vvWezXN5BujETtH/iuTtIIW5CE/SeHN7oNKqnEajgljTcL0fBQQW"
    "M0XAAAAAAnBhJyhMi7zIQMsUcwR/PEwGA3uB5HLOnr+xRrci+FwHMkUtK7v4yo0ZHa"
    "+jPvb6djelPP893k7SagmffZmOkLSOsbNs8CAqsu8HuIDs2mDQAAAAA="
)
API_URLS = {
    "eu": "https://app-service-deu-f0e9ebbb.smarthomecs.de",
    "usa": "https://app-service-usa-fd7cc04c.smarthomecs.com",
    "cn": "https://app-service-chn-31a93883.ibroadlink.com",
    "rus": "https://app-service-rus-b8bbc3be.smarthomecs.com",
}
AC_STATE_PARAMS = [
    "pwr",
    "temp",
    "envtemp",
    "ac_mode",
    "ac_mark",
    "ac_vdir",
    "ac_hdir",
    "scrdisp",
    "ac_slp",
    "ac_astheat",
    "ecomode",
    "ac_clean",
    "ac_health",
    "mldprf",
]
AC_MODE_VALUES = {"cool": 0, "heat": 1, "dry": 2, "fan": 3, "auto": 4}
AC_FAN_VALUES = {
    "auto": 0, "low": 1, "medium": 2, "high": 3, "turbo": 4, "mute": 5,
    "mediumLow": 6, "mediumHigh": 7,
}
AC_FEATURE_PARAMS = {
    "display": "scrdisp",
    "sleep": "ac_slp",
    "eco": "ecomode",
    "ionizer": "ac_health",
    "mildew": "mldprf",
    "self_clean": "ac_clean",
    "vertical_swing": "ac_vdir",
    "horizontal_swing": "ac_hdir",
    "auxiliary_heat": "ac_astheat",
    "child_lock": "childlock",
    "comfortable_wind": "comfwind",
}


class AuxCloudError(RuntimeError):
    def __init__(self, phase: str, status: object, message: str) -> None:
        super().__init__(f"{phase} failed (status={status}): {message}")
        self.phase = phase
        self.status = status


def _encrypt_login_body(key: bytes, data: bytes) -> bytes:
    block_size = 16
    padded = data + (b"\0" * (block_size - (len(data) % block_size)))
    encryptor = Cipher(algorithms.AES(key), modes.CBC(AES_INITIAL_VECTOR)).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


@dataclass(slots=True)
class CloudDevice:
    endpoint_id: str
    name: str
    product_id: str | None
    mac: str | None
    raw: dict[str, Any]

    def public_dict(self) -> dict[str, Any]:
        return {
            "endpoint_id": self.endpoint_id,
            "name": self.name,
            "product_id": self.product_id,
            "mac": self.mac,
            "provider": "aux_cloud",
            "category": "air_conditioner",
        }


class AuxCloudClient:
    def __init__(
        self, region: str = "usa", timeout: float = 12.0, *,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        if region not in API_URLS:
            raise ValueError(f"unsupported AUX Cloud region: {region}")
        self.base_url = API_URLS[region]
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.session = session
        self.login_session: str | None = None
        self.user_id: str | None = None

    def _headers(self, **extra: str) -> dict[str, str]:
        return {
            "Content-Type": "application/x-java-serialized-object",
            "licenseId": LICENSE_ID,
            "lid": LICENSE_ID,
            "language": "en",
            "appVersion": "2.2.10.456537160",
            "User-Agent": (
                "Dalvik/2.1.0 (Linux; U; Android 12; "
                "SM-G991B Build/SP1A.210812.016)"
            ),
            "system": "android",
            "appPlatform": "android",
            "loginsession": self.login_session or "",
            "userid": self.user_id or "",
            **extra,
        }

    async def _request(
        self,
        endpoint: str,
        *,
        headers: dict[str, str] | None = None,
        body: str | bytes | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        context = nullcontext(self.session) if self.session else aiohttp.ClientSession()
        async with context as session:
            async with session.post(
                f"{self.base_url}/{endpoint}",
                headers=headers or self._headers(),
                data=body,
                params=params,
                timeout=self.timeout,
                allow_redirects=False,
            ) as response:
                if 300 <= response.status < 400:
                    raise AuxCloudError("transport", response.status, "unexpected redirect")
                response.raise_for_status()
                return await response.json(content_type=None)

    async def login(self, username: str, password: str) -> None:
        timestamp = time.time()
        password_hash = hashlib.sha1(
            f"{password}{PASSWORD_ENCRYPT_KEY}".encode()
        ).hexdigest()
        payload = json.dumps(
            {
                # The server calls this field email, but legacy white-label accounts
                # may use a numeric username. We intentionally pass it unchanged.
                "email": username,
                "password": password_hash,
                "companyid": COMPANY_ID,
                "lid": LICENSE_ID,
            },
            separators=(",", ":"),
        )
        token = hashlib.md5(f"{payload}{BODY_ENCRYPT_KEY}".encode()).hexdigest()
        key = hashlib.md5(
            f"{timestamp}{TIMESTAMP_TOKEN_ENCRYPT_KEY}".encode()
        ).digest()
        result = await self._request(
            "account/login",
            headers=self._headers(timestamp=str(timestamp), token=token),
            body=_encrypt_login_body(key, payload.encode()),
        )
        if result.get("status") != 0:
            raise AuxCloudError(
                "login", result.get("status", "unknown"), str(result.get("msg", "rejected"))
            )
        self.login_session = result.get("loginsession")
        self.user_id = result.get("userid")
        if not self.login_session or not self.user_id:
            raise AuxCloudError("login", "invalid_response", "session data missing")

    async def list_families(self) -> list[dict[str, Any]]:
        result = await self._request(
            "appsync/group/member/getfamilylist", headers=self._headers()
        )
        if result.get("status") != 0:
            raise AuxCloudError(
                "families", result.get("status", "unknown"), str(result.get("msg", "rejected"))
            )
        return list(result.get("data", {}).get("familyList", []))

    async def list_devices(self, family_id: str) -> list[CloudDevice]:
        result = await self._request(
            "appsync/group/dev/query?action=select",
            headers=self._headers(familyid=family_id),
            body='{"pids":[]}',
        )
        if result.get("status") != 0:
            raise AuxCloudError(
                "devices", result.get("status", "unknown"), str(result.get("msg", "rejected"))
            )
        endpoints = result.get("data", {}).get("endpoints") or []
        devices: list[CloudDevice] = []
        for item in endpoints:
            devices.append(
                CloudDevice(
                    endpoint_id=str(item.get("endpointId", "")),
                    name=str(item.get("friendlyName") or item.get("name") or "AUX device"),
                    product_id=item.get("productId"),
                    mac=item.get("mac"),
                    raw=item,
                )
            )
        return devices

    async def list_shared_devices(self, family_id: str) -> list[CloudDevice]:
        """List devices shared into this account."""
        result = await self._request(
            "appsync/group/sharedev/querylist?querytype=shared",
            headers=self._headers(familyid=family_id),
            body='{"endpointId":""}',
        )
        if result.get("status") != 0:
            raise AuxCloudError(
                "shared_devices",
                result.get("status", "unknown"),
                str(result.get("msg", "rejected")),
            )
        shared = result.get("data", {}).get("shareFromOther") or []
        devices: list[CloudDevice] = []
        for entry in shared:
            item = entry.get("devinfo", entry)
            devices.append(
                CloudDevice(
                    endpoint_id=str(item.get("endpointId", "")),
                    name=str(item.get("friendlyName") or item.get("name") or "Shared AUX device"),
                    product_id=item.get("productId"),
                    mac=item.get("mac"),
                    raw=item,
                )
            )
        return devices

    def _directive_header(
        self, namespace: str, name: str, message_id_prefix: str, **extra: str
    ) -> dict[str, str]:
        timestamp = int(time.time())
        return {
            "namespace": namespace,
            "name": name,
            "interfaceVersion": "2",
            "senderId": "sdk",
            "messageId": f"{message_id_prefix}-{timestamp}",
            **extra,
        }

    async def _act_device_params(
        self,
        device: CloudDevice,
        act: str,
        requested: list[str] | None = None,
        values: list[list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Execute the AUX key/value protocol for a discovered device."""
        if act not in {"get", "set"}:
            raise ValueError("act must be get or set")
        raw = device.raw
        requested = list(requested or [])
        values = list(values or [])
        if act == "set" and len(requested) != len(values):
            raise ValueError("set parameters and values must have equal length")
        try:
            cookie = json.loads(base64.b64decode(raw["cookie"]).decode())
            mapped_cookie = base64.b64encode(
                json.dumps(
                    {
                        "device": {
                            "id": cookie["terminalid"],
                            "key": cookie["aeskey"],
                            "devSession": raw["devSession"],
                            "aeskey": cookie["aeskey"],
                            "did": raw["endpointId"],
                            "pid": raw["productId"],
                            "mac": raw["mac"],
                        }
                    },
                    separators=(",", ":"),
                ).encode()
            ).decode()
        except (KeyError, ValueError, TypeError) as exc:
            raise AuxCloudError("state", "invalid_device", "cloud metadata incomplete") from exc

        payload: dict[str, Any] = {
            "act": act,
            "params": requested,
            "vals": values,
            "did": raw["endpointId"],
        }
        if len(requested) == 1 and act == "get":
            payload["vals"] = [[{"val": 0, "idx": 1}]]
        request_data = {
            "directive": {
                "header": self._directive_header(
                    "DNA.KeyValueControl",
                    "KeyValueControl",
                    raw["endpointId"],
                    timstamp=str(int(time.time())),
                ),
                "endpoint": {
                    "devicePairedInfo": {
                        "did": raw["endpointId"],
                        "pid": raw["productId"],
                        "mac": raw["mac"],
                        "devicetypeflag": raw["devicetypeFlag"],
                        "cookie": mapped_cookie,
                    },
                    "endpointId": raw["endpointId"],
                    "cookie": {},
                    "devSession": raw["devSession"],
                },
                "payload": payload,
            }
        }
        result = await self._request(
            "device/control/v2/sdkcontrol",
            headers=self._headers(),
            body=json.dumps(request_data, separators=(",", ":")),
            params={"license": SDK_LICENSE},
        )
        event = result.get("event", {})
        response_payload = event.get("payload", {})
        if event.get("header", {}).get("name") != "Response" or "data" not in response_payload:
            raise AuxCloudError(
                "state", response_payload.get("status", "unknown"), str(response_payload.get("msg", "rejected"))
            )
        decoded = json.loads(response_payload["data"])
        params = decoded.get("params", [])
        values = decoded.get("vals", [])
        return {
            name: values[index][0].get("val")
            for index, name in enumerate(params)
            if index < len(values) and values[index]
        }

    async def get_device_params(
        self, device: CloudDevice, requested: list[str] | None = None
    ) -> dict[str, Any]:
        """Read operational parameters without changing device state."""
        return await self._act_device_params(device, "get", requested)

    async def set_device_params(
        self, device: CloudDevice, values: dict[str, Any]
    ) -> dict[str, Any]:
        """Write selected parameters. Caller must enforce the read-only policy."""
        names = list(values)
        encoded = [[{"idx": 1, "val": values[name]}] for name in names]
        return await self._act_device_params(device, "set", names, encoded)

    @staticmethod
    def normalize_ac_state(
        params: dict[str, Any], product_id: str | None = None
    ) -> dict[str, Any]:
        mode_names = {value: name for name, value in AC_MODE_VALUES.items()}
        fan_names = {value: name for name, value in AC_FAN_VALUES.items()}
        raw_temp = params.get("temp", params.get("ac_temp"))
        temperature = raw_temp / 10 if isinstance(raw_temp, (int, float)) and raw_temp > 100 else raw_temp
        raw_room = params.get("envtemp", params.get("ac_envtemp"))
        room_temperature = raw_room / 10 if isinstance(raw_room, (int, float)) and raw_room > 100 else raw_room
        raw_mode = params.get("ac_mode", params.get("mode"))
        raw_fan = params.get("ac_mark", params.get("ac_fanspeed", params.get("fanspeed")))
        raw_power = params.get("pwr", params.get("ac_pwr"))
        product_code = (product_id or "").lower()[-8:]
        extended_fan = product_code in {"28620000", "c5510000"}
        vrv = product_code in {"56ac0000", "a44e0000"}
        features = {
            name: bool(params[param])
            for name, param in AC_FEATURE_PARAMS.items()
            if params.get(param) in (0, 1) and not (vrv and name == "horizontal_swing")
        }
        return {
            **{name: features.get(name) for name in AC_FEATURE_PARAMS},
            "power": bool(raw_power) if raw_power in (0, 1) else None,
            "target_temperature": temperature,
            "room_temperature": room_temperature,
            "mode": mode_names.get(raw_mode, raw_mode),
            "fan_mode": fan_names.get(raw_fan, raw_fan),
            "turbo": raw_fan == AC_FAN_VALUES["turbo"],
            "raw_state": params,
            "source": "aux_cloud",
            "category": "air_conditioner",
            "supported_modes": [
                mode for mode in AC_MODE_VALUES
                if mode != "auto" or not (extended_fan or product_code == "45620000")
            ] if raw_mode is not None else [],
            "supported_fan_modes": [
                fan for fan in AC_FAN_VALUES
                if (fan in {"low", "medium", "high"} if vrv else (
                    extended_fan or fan not in {"mediumLow", "mediumHigh"}
                ))
            ] if raw_fan is not None else [],
            "supported_features": list(features),
        }

    async def read_all_states(self, username: str, password: str) -> dict[str, Any]:
        await self.login(username, password)
        devices = await self._list_account_devices()
        slots = asyncio.Semaphore(4)

        async def read(device: CloudDevice) -> dict[str, Any]:
            try:
                async with slots:
                    params = await self.get_device_params(device)
                return {"device": device.public_dict(), "state": self.normalize_ac_state(params, device.product_id)}
            except (AuxCloudError, aiohttp.ClientError, TimeoutError) as exc:
                return {"device": device.public_dict(), "state": None, "error": str(exc)}

        return {"login": "ok", "devices": await asyncio.gather(*(read(device) for device in devices))}

    async def _list_account_devices(self) -> list[CloudDevice]:
        """Return owned and shared devices once, even across multiple families."""
        unique: dict[str, CloudDevice] = {}
        for family in await self.list_families():
            family_id = str(family.get("familyid", ""))
            for device in await self.list_devices(family_id):
                unique[device.endpoint_id] = device
            for device in await self.list_shared_devices(family_id):
                unique.setdefault(device.endpoint_id, device)
        return list(unique.values())

    @staticmethod
    def _select_device(
        devices: list[CloudDevice], endpoint_id: str | None
    ) -> CloudDevice:
        if endpoint_id:
            for device in devices:
                if device.endpoint_id == endpoint_id:
                    return device
            raise AuxCloudError(
                "device", "not_found", f"device {endpoint_id} is not available"
            )
        if len(devices) != 1:
            raise AuxCloudError(
                "device",
                "ambiguous_device",
                f"device_id is required; found {len(devices)} devices",
            )
        return devices[0]

    async def set_power_confirmed(
        self,
        username: str,
        password: str,
        value: bool,
        endpoint_id: str | None = None,
    ) -> dict[str, Any]:
        """Set power on one selected account device and confirm with a fresh read."""
        await self.login(username, password)
        device = self._select_device(await self._list_account_devices(), endpoint_id)
        before_params = await self.get_device_params(device)
        before = self.normalize_ac_state(before_params, device.product_id)
        if before["power"] is None:
            raise ValueError("power control is unavailable on this device")
        await self.set_device_params(device, {"pwr": 1 if value else 0})
        # The cloud/device path is asynchronous; allow it to settle before confirmation.
        await asyncio.sleep(1.5)
        after_params = await self.get_device_params(device)
        after = self.normalize_ac_state(after_params, device.product_id)
        confirmed = after["power"] is value
        return {
            "device": device.public_dict(),
            "requested_power": value,
            "before": before,
            "after": after,
            "confirmed": confirmed,
        }

    async def set_climate_confirmed(
        self,
        username: str,
        password: str,
        *,
        endpoint_id: str | None = None,
        temperature: float | None = None,
        mode: str | None = None,
        fan: str | None = None,
    ) -> dict[str, Any]:
        requested: dict[str, Any] = {}
        if temperature is not None:
            if not 16 <= temperature <= 32 or (temperature * 2) % 1:
                raise ValueError("temperature must be 16..32 in 0.5 °C increments")
            requested["temp"] = int(temperature * 10)
        if mode is not None:
            if mode not in AC_MODE_VALUES:
                raise ValueError(f"unsupported AUX mode: {mode}")
            requested["ac_mode"] = AC_MODE_VALUES[mode]
        if fan is not None:
            if fan not in AC_FAN_VALUES:
                raise ValueError(f"unsupported AUX fan mode: {fan}")
            requested["ac_mark"] = AC_FAN_VALUES[fan]
        if not requested:
            raise ValueError("at least one climate value is required")

        await self.login(username, password)
        device = self._select_device(await self._list_account_devices(), endpoint_id)
        before = self.normalize_ac_state(
            await self.get_device_params(device), device.product_id
        )
        if mode is not None and mode not in before["supported_modes"]:
            raise ValueError(f"AUX mode is unavailable on this device: {mode}")
        if fan is not None and fan not in before["supported_fan_modes"]:
            raise ValueError(f"AUX fan mode is unavailable on this device: {fan}")
        await self.set_device_params(device, requested)
        await asyncio.sleep(1.5)
        after = self.normalize_ac_state(
            await self.get_device_params(device), device.product_id
        )
        checks: list[bool] = []
        if temperature is not None:
            checks.append(after["target_temperature"] == temperature)
        if mode is not None:
            checks.append(after["mode"] == mode)
        if fan is not None:
            checks.append(after["fan_mode"] == fan)
        return {
            "device": device.public_dict(),
            "requested": {"temperature": temperature, "mode": mode, "fan": fan},
            "before": before,
            "after": after,
            "confirmed": all(checks),
        }

    async def set_feature_confirmed(
        self,
        username: str,
        password: str,
        *,
        endpoint_id: str,
        feature: str,
        value: bool,
    ) -> dict[str, Any]:
        """Set one documented boolean AUX feature and verify a fresh state read."""
        if feature not in AC_FEATURE_PARAMS:
            raise ValueError(f"unsupported feature: {feature}")
        await self.login(username, password)
        device = self._select_device(await self._list_account_devices(), endpoint_id)
        before = self.normalize_ac_state(await self.get_device_params(device), device.product_id)
        if feature not in before["supported_features"]:
            raise ValueError(f"AUX feature is unavailable on this device: {feature}")
        await self.set_device_params(
            device, {AC_FEATURE_PARAMS[feature]: 1 if value else 0}
        )
        await asyncio.sleep(1.5)
        after = self.normalize_ac_state(await self.get_device_params(device), device.product_id)
        return {
            "device": device.public_dict(),
            "feature": feature,
            "requested_value": value,
            "before": before,
            "after": after,
            "confirmed": after[feature] is value,
        }

    async def discover(self, username: str, password: str) -> dict[str, Any]:
        await self.login(username, password)
        families = await self.list_families()
        output: list[dict[str, Any]] = []
        for family in families:
            family_id = str(family.get("familyid", ""))
            devices = await self.list_devices(family_id)
            shared_devices = await self.list_shared_devices(family_id)
            output.append(
                {
                    "family_id": family_id,
                    "family_name": family.get("name") or "Home",
                    "devices": [device.public_dict() for device in devices],
                    "shared_devices": [
                        device.public_dict() for device in shared_devices
                    ],
                }
            )
        return {"login": "ok", "families": output}
