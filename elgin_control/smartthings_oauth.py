"""OAuth authorization and rotating-token storage for SmartThings."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import aiohttp
from cryptography.fernet import Fernet, InvalidToken

from .history import ActivityStore

# OAuth-In/API_ONLY apps created by the SmartThings CLI use the legacy OAuth
# endpoints. The /v1/oauth endpoints belong to the newer API Access App flow.
OAUTH_BASE_URL = "https://api.smartthings.com/oauth"
PROVIDER = "smartthings"
SCOPES = "r:locations:* r:devices:* x:devices:*"


class SmartThingsOAuthError(RuntimeError):
    pass


class SmartThingsGrantRejected(SmartThingsOAuthError):
    pass


class SmartThingsOAuthManager:
    def __init__(
        self,
        store: ActivityStore,
        *,
        client_id: str | None,
        client_secret: str | None,
        redirect_uri: str | None,
        encryption_secret: str | None,
        refresh_lock: asyncio.Lock,
    ) -> None:
        self.store = store
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.encryption_secret = encryption_secret
        self.refresh_lock = refresh_lock

    @property
    def configured(self) -> bool:
        return bool(
            self.client_id
            and self.client_secret
            and self.redirect_uri
            and self.encryption_secret
        )

    def _require_config(self) -> None:
        if not self.configured:
            raise SmartThingsOAuthError("SmartThings OAuth is not configured")

    def _cipher(self) -> Fernet:
        self._require_config()
        key = base64.urlsafe_b64encode(
            hashlib.sha256(str(self.encryption_secret).encode()).digest()
        )
        return Fernet(key)

    def _load(self) -> dict[str, Any] | None:
        encrypted = self.store.get_oauth_bundle(PROVIDER)
        if not encrypted:
            return None
        try:
            payload = self._cipher().decrypt(encrypted.encode())
            value = json.loads(payload)
        except (InvalidToken, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise SmartThingsOAuthError("Stored SmartThings authorization is unreadable") from exc
        return value if isinstance(value, dict) else None

    def _save(self, bundle: dict[str, Any]) -> None:
        if not bundle.get("access_token") or not bundle.get("refresh_token"):
            raise SmartThingsOAuthError("SmartThings did not return both OAuth tokens")
        normalized = dict(bundle)
        normalized["expires_at"] = int(time.time()) + int(bundle.get("expires_in", 86400))
        encrypted = self._cipher().encrypt(
            json.dumps(normalized, separators=(",", ":")).encode()
        ).decode()
        self.store.set_oauth_bundle(PROVIDER, encrypted)

    def is_connected(self) -> bool:
        if not self.configured:
            return False
        try:
            return self._load() is not None
        except SmartThingsOAuthError:
            return False

    def authorization_url(self) -> str:
        self._require_config()
        state = self._signed_state()
        return f"{OAUTH_BASE_URL}/authorize?{urlencode({
            'client_id': self.client_id,
            'scope': SCOPES,
            'response_type': 'code',
            'redirect_uri': self.redirect_uri,
            'state': state,
        })}"

    def _signed_state(self) -> str:
        payload = f"{int(time.time())}.{secrets.token_urlsafe(18)}"
        signature = hmac.new(
            str(self.encryption_secret).encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        return base64.urlsafe_b64encode(f"{payload}.{signature}".encode()).decode()

    def verify_state(self, state: str) -> None:
        self._require_config()
        try:
            decoded = base64.urlsafe_b64decode(state.encode()).decode()
            issued_text, nonce, supplied = decoded.split(".", 2)
            payload = f"{issued_text}.{nonce}"
            expected = hmac.new(
                str(self.encryption_secret).encode(), payload.encode(), hashlib.sha256
            ).hexdigest()
            valid = hmac.compare_digest(supplied, expected)
            fresh = 0 <= int(time.time()) - int(issued_text) <= 600
        except (ValueError, TypeError):
            valid = fresh = False
        if not valid or not fresh:
            raise SmartThingsOAuthError("Invalid or expired OAuth state")

    async def _token_request(self, fields: dict[str, str]) -> dict[str, Any]:
        self._require_config()
        auth = aiohttp.BasicAuth(str(self.client_id), str(self.client_secret))
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{OAUTH_BASE_URL}/token",
                data=fields,
                auth=auth,
                headers={"Accept": "application/json"},
                allow_redirects=False,
            ) as response:
                try:
                    data = await response.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    data = None
                if response.status >= 300 or not isinstance(data, dict):
                    if isinstance(data, dict) and data.get("error") == "invalid_grant":
                        raise SmartThingsGrantRejected("SmartThings rejected the grant")
                    raise SmartThingsOAuthError(f"SmartThings OAuth HTTP {response.status}")
                return data

    async def exchange_code(self, code: str, state: str) -> None:
        self.verify_state(state)
        bundle = await self._token_request({
            "grant_type": "authorization_code",
            "code": code,
            "client_id": str(self.client_id),
            "redirect_uri": str(self.redirect_uri),
        })
        self._save(bundle)

    async def access_token(self, force_refresh: bool = False) -> str:
        bundle = self._load()
        if not bundle:
            raise SmartThingsOAuthError("SmartThings account is not connected")
        access_before_lock = str(bundle["access_token"])
        if not force_refresh and int(bundle.get("expires_at", 0)) > int(time.time()) + 300:
            return str(bundle["access_token"])
        async with self.refresh_lock:
            bundle = self._load()
            if not bundle:
                raise SmartThingsOAuthError("SmartThings account is not connected")
            if force_refresh and str(bundle["access_token"]) != access_before_lock:
                return str(bundle["access_token"])
            if not force_refresh and int(bundle.get("expires_at", 0)) > int(time.time()) + 300:
                return str(bundle["access_token"])
            refreshed = await self._token_request({
                "grant_type": "refresh_token",
                "refresh_token": str(bundle["refresh_token"]),
                "client_id": str(self.client_id),
            })
            self._save(refreshed)
            return str(refreshed["access_token"])

    def disconnect(self) -> None:
        self.store.delete_oauth_bundle(PROVIDER)
