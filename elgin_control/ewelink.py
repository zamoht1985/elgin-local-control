"""eWeLink OAuth 2.0 and opt-in control of individual switch channels."""

import asyncio
import base64
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import aiohttp
from cryptography.fernet import Fernet

from .history import ActivityStore

CALLBACK = "/api/ewelink/oauth/callback"
HOSTS = {
    "us": "https://us-apia.coolkit.cc",
    "eu": "https://eu-apia.coolkit.cc",
    "as": "https://as-apia.coolkit.cc",
    "cn": "https://cn-apia.coolkit.cn",
}


class EWeLinkError(RuntimeError):
    pass


def signature(secret: str, message: bytes) -> str:
    return base64.b64encode(hmac.digest(secret.encode(), message, "sha256")).decode()


def channels(data: dict) -> dict:
    lights = {}
    for thing in data.get("thingList", []):
        if thing.get("itemType") not in (1, 2):
            continue
        item = thing.get("itemData") or {}
        device_id = item.get("deviceid")
        if not device_id:
            continue
        params = item.get("params") or {}
        names = (item.get("tags") or {}).get("ck_channel_name") or {}
        for switch in params.get("switches") or [params]:
            outlet = switch.get("outlet")
            if outlet is not None and (type(outlet) is not int or outlet < 0):
                continue
            power = switch.get("switch")
            if power not in ("on", "off"):
                continue
            name = item.get("name") or device_id
            endpoint = f"ewelink:{device_id}"
            if outlet is not None:
                endpoint += f":{outlet}"
                alias = names.get(str(outlet)) if isinstance(names, dict) else None
                name += f" · {alias or outlet + 1}"
            device = {"endpoint_id": endpoint, "name": name, "provider": "ewelink", "category": "light"}
            state = {"power": power == "on", "source": "ewelink", "category": "light", "supported_features": []}
            lights[endpoint] = {"device": device, "state": state if item.get("online") is True else None}
    return lights


class EWeLink:
    def __init__(self, store: ActivityStore, secret: str, origin: str, session: aiohttp.ClientSession):
        self.store = store
        key = hmac.digest(secret.encode(), b"ewelink-oauth-v1", "sha256")
        self.cipher = Fernet(base64.urlsafe_b64encode(key))
        self.redirect = origin + CALLBACK
        self.session = session
        self.lock = asyncio.Lock()
        self.next_call = 0.0
        self.cache_until = 0.0
        self.cache_owner = None
        self.cache = {}

    def _save(self, key, value):
        self.store.set_oauth_bundle(key, self.cipher.encrypt(json.dumps(value).encode()).decode())

    def _load(self, key="ewelink", ttl=None):
        raw = self.store.get_oauth_bundle(key)
        if not raw:
            return {}
        return json.loads(self.cipher.decrypt(raw.encode(), ttl=ttl))

    def enabled(self):
        return bool(self.store.get_oauth_bundle("ewelink"))

    async def start(self, app_id, secret):
        async with self.lock:
            state = secrets.token_hex(24)
            seq = str(int(time.time() * 1000))
            self._save("ewelink-pending", {"app": app_id, "secret": secret, "state": state})
            return "https://c2ccdn.coolkit.cc/oauth/index.html?" + urlencode({
                "clientId": app_id, "seq": seq, "state": state,
                "authorization": signature(secret, f"{app_id}_{seq}".encode()),
                "redirectUrl": self.redirect, "nonce": secrets.token_hex(4),
                "grantType": "authorization_code", "showQRCode": "true",
            })

    async def _call(self, account, path, body=None, query=None, *, signed=False):
        await asyncio.sleep(max(0, self.next_call - time.monotonic()))
        self.next_call = time.monotonic() + 0.6
        payload = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        auth = "Sign " + signature(account["secret"], payload) if signed else "Bearer " + account["at"]
        headers = {"X-CK-Appid": account["app"], "X-CK-Nonce": secrets.token_hex(4),
                   "Authorization": auth, "Content-Type": "application/json"}
        async with self.session.request(
            "POST" if payload else "GET", HOSTS[account["region"]] + "/v2/" + path,
            data=payload, params=query, headers=headers, allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=12),
        ) as response:
            if response.status != 200:
                raise EWeLinkError(f"eWeLink HTTP {response.status}")
            result = await response.json(content_type=None)
        if result.get("error") != 0:
            raise EWeLinkError("eWeLink recusou a solicitação.")
        return result.get("data") or {}

    async def exchange(self, state, region, code):
        async with self.lock:
            account = self._load("ewelink-pending", ttl=600)
            if not account or region not in HOSTS or not hmac.compare_digest(account.pop("state"), state):
                raise EWeLinkError("Autorização inválida.")
            self.store.delete_oauth_bundle("ewelink-pending")
            account["region"] = region
            data = await self._call(account, "user/oauth/token", {
                "code": code, "redirectUrl": self.redirect, "grantType": "authorization_code",
            }, signed=True)
            if not data.get("accessToken") or not data.get("refreshToken"):
                raise EWeLinkError("Autorização incompleta.")
            account.update(at=data["accessToken"], rt=data["refreshToken"],
                           expires=int(data["atExpiredTime"]) / 1000, selected=[])
            self._save("ewelink-candidate", account)
            self.cache_until = 0

    async def _account(self, key="ewelink"):
        account = self._load(key)
        if not account:
            raise EWeLinkError("Conecte o eWeLink.")
        if account["expires"] <= time.time() + 300:
            data = await self._call(account, "user/refresh", {"rt": account["rt"]}, signed=True)
            if not data.get("at") or not data.get("rt"):
                raise EWeLinkError("Renove a autorização do eWeLink.")
            account.update(at=data["at"], rt=data["rt"], expires=time.time() + 29 * 86400)
            self._save(key, account)
        return account

    async def _devices(self, account):
        if time.monotonic() >= self.cache_until or self.cache_owner != account["at"]:
            data = await self._call(account, "device/thing", query={"num": "0"})
            self.cache = channels(data)
            self.cache_owner = account["at"]
            self.cache_until = time.monotonic() + 15
        return self.cache

    async def configure(self, selected=None):
        async with self.lock:
            key = "ewelink-candidate" if self.store.get_oauth_bundle("ewelink-candidate") else "ewelink"
            account = await self._account(key)
            devices = await self._devices(account)
            if selected is not None:
                if not selected or not set(selected).issubset(devices):
                    raise EWeLinkError("Canal desconhecido.")
                account["selected"] = list(dict.fromkeys(selected))
                self._save("ewelink", account)
                if key == "ewelink-candidate":
                    self.store.delete_oauth_bundle(key)
            return {"channels": [item["device"] for item in devices.values()], "selected": account["selected"]}

    async def read_all_states(self):
        async with self.lock:
            account = await self._account()
            devices = await self._devices(account)
            return {"devices": [devices[key] for key in account["selected"] if key in devices]}

    async def set_power_confirmed(self, endpoint, value):
        async with self.lock:
            account = await self._account()
            if endpoint not in account["selected"]:
                raise ValueError("Canal de iluminação não autorizado.")
            devices = await self._devices(account)
            item = devices.get(endpoint)
            if not item or not item["state"]:
                raise ValueError("Luz indisponível.")
            _, device_id, *outlets = endpoint.split(":")
            desired = "on" if value else "off"
            params = {"switch": desired}
            if outlets:
                params = {"switches": [{"outlet": int(outlets[0]), "switch": desired}]}
            target = {"type": 1, "id": device_id}
            previous_deadline = self.cache_until
            self.cache_until = 0
            await self._call(account, "device/thing/status", {**target, "params": params})
            after = None
            for delay in (0.8, 1.5, 2.0):
                await asyncio.sleep(delay)
                data = await self._call(account, "device/thing/status", query=target)
                snapshot = channels({"thingList": [{"itemType": 1, "itemData": {
                    "deviceid": device_id, "online": True, "params": data.get("params"),
                }}]})
                after = snapshot.get(endpoint, {}).get("state")
                if after and after["power"] is value:
                    devices[endpoint] = {"device": item["device"], "state": after}
                    self.cache_until = previous_deadline
                    break
            return {"device": item["device"], "before": item["state"], "after": after,
                    "requested_power": value, "confirmed": bool(after and after["power"] is value)}
