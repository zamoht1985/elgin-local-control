import asyncio
import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from elgin_control import api
from elgin_control.ewelink import CALLBACK, EWeLink, channels, signature
from elgin_control.history import ActivityStore


def inventory():
    return {"thingList": [
        {"itemType": 1, "itemData": {"deviceid": "wall", "name": "Sala", "online": True,
            "params": {"switches": [{"outlet": 0, "switch": "off"}, {"outlet": 1, "switch": "on"}]}}},
        {"itemType": 2, "itemData": {"deviceid": "plug", "name": "Tomada", "online": False,
            "params": {"switch": "on"}}},
        {"itemType": 3, "itemData": {"deviceid": "group", "params": {"switch": "on"}}},
    ]}


def test_ewelink_signature_and_channel_identity():
    assert signature("abc", b"ABC_123") == "v1+mfNY2ukxswM8sZOTg99srZsVnUVv9DGXeav1096M="
    result = channels(inventory())
    assert list(result) == ["ewelink:wall:0", "ewelink:wall:1", "ewelink:plug"]
    assert result["ewelink:plug"]["state"] is None
    assert result["ewelink:wall:1"]["state"]["power"] is True


def test_authorization_selection_and_verified_switch(tmp_path, monkeypatch):
    store = ActivityStore(tmp_path / "test.db")
    monkeypatch.setattr(api, "activity_store", store)
    monkeypatch.setattr(api.settings, "api_token", "test-token")
    monkeypatch.setattr(api.settings, "read_only", False)
    monkeypatch.setattr(api, "_smartthings_available", lambda: True)
    samsung = AsyncMock()
    monkeypatch.setattr(api, "_read_smartthings_states", samsung)
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(api.app) as client:
        assert client.post("/api/ewelink/channels").status_code in (401, 403)
        start = client.post("/api/ewelink/oauth/start", headers=headers,
                            json={"app_id": "abc", "secret": "hidden-secret"})
        url = start.json()["url"]
        assert "hidden-secret" not in url
        state = parse_qs(urlsplit(url).query)["state"][0]
        params = {"code": "code", "region": "us", "state": state}
        request = AsyncMock(side_effect=[
            {"accessToken": "hidden-at", "refreshToken": "hidden-rt", "atExpiredTime": (time.time() + 3600) * 1000},
            inventory(), {}, {"params": {"switches": [{"outlet": 0, "switch": "on"}]}},
        ])
        monkeypatch.setattr(api.ewelink, "_call", request)
        assert client.get(CALLBACK, params={**params, "region": "xx"}).status_code == 400
        assert client.get(CALLBACK, params={**params, "state": "a"*48}).status_code == 400
        assert client.get(CALLBACK, params=params).status_code == 200
        assert client.get(CALLBACK, params=params).status_code == 400
        assert not api.ewelink.enabled()
        assert client.post("/api/ewelink/channels", headers=headers, json=["bogus"]).status_code == 502
        selected = ["ewelink:wall:0"]
        assert client.post("/api/ewelink/channels", headers=headers, json=selected).json()["selected"] == selected
        assert "hidden" not in store.get_oauth_bundle("ewelink")
        reply = client.get("/api/cloud/state?scope=lights", headers=headers)
        assert len(reply.json()["devices"]) == 1
        assert reply.json()["devices"][0]["state"]["power"] is False
        samsung.assert_not_awaited()
        power = "/api/cloud/power"
        assert client.post(power, headers=headers, json={"device_id": "ewelink:wall:1", "value": True}).status_code == 422
        result = client.post(power, headers=headers, json={"device_id": selected[0], "value": True})
        assert result.json()["confirmed"] is True
        assert request.await_args_list[2].args[2]["params"] == {"switches": [{"outlet": 0, "switch": "on"}]}
        assert "hidden" not in result.text


def test_refresh_is_serialized_and_cached(tmp_path):
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = 200
    response.json = AsyncMock(side_effect=[
        {"error": 0, "data": {"at": "new", "rt": "rotated"}},
        {"error": 0, "data": inventory()},
    ])
    client = EWeLink(ActivityStore(tmp_path / "test.db"), "key", "https://example.org", session)
    client._save("ewelink", {"app": "abc", "secret": "secret", "at": "expired", "rt": "old",
                             "region": "us", "expires": 0, "selected": ["ewelink:wall:1"]})

    async def read():
        first, second = await asyncio.gather(client.read_all_states(), client.read_all_states())
        assert first == second
        assert first["devices"][0]["state"]["power"] is True

    asyncio.run(read())
    refresh, listing = session.request.call_args_list
    assert json.loads(refresh.kwargs["data"]) == {"rt": "old"}
    assert refresh.kwargs["headers"]["Authorization"].startswith("Sign ")
    assert listing.kwargs["headers"]["Authorization"] == "Bearer new"
    assert client._load()["rt"] == "rotated"


def test_ewelink_timer_uses_selected_light_and_requires_confirmation(tmp_path, monkeypatch):
    store = ActivityStore(tmp_path / "timers.db")
    monkeypatch.setattr(api, "activity_store", store)
    monkeypatch.setattr(api.settings, "read_only", False)
    client = EWeLink(store, "key", "https://example.org", MagicMock())
    monkeypatch.setattr(api, "ewelink", client)
    client._save("ewelink", {"at": "test", "expires": time.time() + 3600, "selected": ["ewelink:wall:1"]})
    client._call = AsyncMock(side_effect=[
        inventory(), {}, {"params": {"switches": [{"outlet": 1, "switch": "off"}]}},
    ])
    timer = store.create_timer("ewelink:wall:1", "Sala", False, datetime.now(timezone.utc))
    asyncio.run(api._execute_timer(timer["id"]))
    assert store.get_timer(timer["id"])["status"] == "completed"
    assert client._call.await_args_list[1].args[2]["params"] == {"switches": [{"outlet": 1, "switch": "off"}]}
