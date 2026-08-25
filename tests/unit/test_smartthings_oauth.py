import asyncio
import time

from elgin_control.history import ActivityStore
from elgin_control.smartthings_oauth import SmartThingsOAuthManager


def _manager(tmp_path):
    return SmartThingsOAuthManager(
        ActivityStore(tmp_path / "oauth.db"),
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://example.test/api/smartthings/oauth/callback",
        encryption_secret="a-long-encryption-secret",
        refresh_lock=asyncio.Lock(),
    )


def test_state_is_signed_and_authorization_url_has_required_scopes(tmp_path) -> None:
    manager = _manager(tmp_path)
    state = manager._signed_state()

    manager.verify_state(state)
    url = manager.authorization_url()

    assert url.startswith("https://api.smartthings.com/v1/oauth/authorize?")
    assert "r%3Adevices%3A%2A" in url
    assert "x%3Adevices%3A%2A" in url


def test_oauth_bundle_is_encrypted_and_refreshed_atomically(tmp_path) -> None:
    manager = _manager(tmp_path)
    manager._save({
        "access_token": "old-access",
        "refresh_token": "old-refresh",
        "expires_in": -1,
    })
    raw = manager.store.get_oauth_bundle("smartthings")
    assert raw and "old-access" not in raw and "old-refresh" not in raw

    async def fake_request(fields):
        assert fields["refresh_token"] == "old-refresh"
        return {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 86400,
        }

    manager._token_request = fake_request
    token = asyncio.run(manager.access_token())

    assert token == "new-access"
    saved = manager._load()
    assert saved["refresh_token"] == "new-refresh"
    assert saved["expires_at"] > int(time.time())


def test_fresh_access_token_does_not_refresh(tmp_path) -> None:
    manager = _manager(tmp_path)
    manager._save({
        "access_token": "still-valid",
        "refresh_token": "unused-refresh",
        "expires_in": 86400,
    })

    assert asyncio.run(manager.access_token()) == "still-valid"
