from fastapi.testclient import TestClient

from elgin_control.api import app, settings
from elgin_control.history import ActivityStore


def test_control_panel_is_served() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Controle da Casa" in response.text
    assert '<circle cx="9" cy="14" r="1.35"' in response.text
    assert 'id="gauge"' in response.text
    assert 'id="device-list"' in response.text
    assert 'class="panel hero device-detail" hidden' in response.text
    assert "Ajustes de clima" in response.text
    assert 'id="create-timer"' in response.text
    assert 'id="history-list"' in response.text
    assert ".device-list { display:flex; flex-direction:column" in response.text
    assert "overflow-x:auto" not in response.text
    assert ".gauge { width:min(58vw,220px)" in response.text
    assert 'id="power-toggle"' in response.text
    assert 'id="header-refresh"' in response.text
    assert ".lights-entry { border-color:rgba(255,216,107,.24)" in response.text
    assert response.text.count('id="power-action-label"') == 1
    assert "button { touch-action:manipulation" in response.text
    assert "grid-template-columns:64px minmax(0,1fr) 64px" in response.text
    assert "@media(max-width:520px)" in response.text
    assert "calc(16px + env(safe-area-inset-top,0px))" in response.text
    assert "max(12px,env(safe-area-inset-left,0px))" in response.text
    assert 'rel="apple-touch-icon"' in response.text
    assert 'rel="manifest" href="/manifest.webmanifest"' in response.text


def test_dashboard_script_is_served() -> None:
    response = TestClient(app).get("/assets/app.js")
    assert response.status_code == 200
    assert "async function createTimer" in response.text
    assert 'powerToggle.dataset.power = String(requestedPower)' in response.text
    assert response.headers["content-type"].startswith("text/javascript")
    assert 'state.source === "smartthings" ? "Nuvem Samsung"' in response.text
    assert "supported_fan_modes" in response.text
    assert 'power.className = "device-card-power"' in response.text
    assert 'state.power ? "Ligado" : "Desligado"' in response.text
    assert 'M8.5 14.5a6 6 0 1 1 7 0' in response.text
    assert 'querySelector("#header-refresh").addEventListener("click", refresh)' in response.text


def test_equipment_readings_share_the_refresh_panel_before_timer_and_history() -> None:
    page = TestClient(app).get("/").text
    readings = page[page.index('aria-labelledby="reading-title"'):].split("</section>", 1)[0]
    for element_id in ("refresh", "room-temperature", "reading-target", "reading-mode", "fan", "source"):
        assert f'id="{element_id}"' in readings
    assert page.index('id="reading-title"') < page.index('id="create-timer"') < page.index('id="history-list"')


def test_lights_page_and_script_are_served() -> None:
    client = TestClient(app)
    page = client.get("/lights")
    script = client.get("/assets/lights.js")

    assert page.status_code == 200
    assert "Luzes · Controle da Casa" in page.text
    assert 'id="all-off"' in page.text
    assert 'id="settings"' in page.text
    assert "env(safe-area-inset-top,0px)" in page.text
    assert "env(safe-area-inset-bottom,0px)" in page.text
    assert script.status_code == 200
    assert 'item.device.category === "light"' in script.text
    assert 'role", "switch"' in script.text
    assert "const pendingIds = new Set()" in script.text
    assert "pendingIds.has(item.device.endpoint_id)" in script.text


def test_app_icon_and_manifest_are_served() -> None:
    client = TestClient(app)
    svg = client.get("/assets/app-icon.svg")
    png = client.get("/assets/app-icon-180.png")
    manifest = client.get("/manifest.webmanifest")

    assert svg.status_code == 200
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert '<path d="M3 11.5 12 4l9 7.5' in svg.text
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert manifest.status_code == 200
    assert manifest.json()["name"] == "Controle da Casa"
    assert manifest.json()["display"] == "standalone"


def test_health_reports_boolean_read_only_mode() -> None:
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert isinstance(response.json()["read_only"], bool)


def test_cloud_endpoint_requires_token(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).get("/api/cloud/state")
    assert response.status_code == 401


def test_cloud_endpoint_rejects_wrong_token(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).get(
        "/api/cloud/state", headers={"Authorization": "Bearer wrong"}
    )
    assert response.status_code == 401


def test_cloud_state_includes_smartthings_lights(monkeypatch, tmp_path) -> None:
    import elgin_control.api as api_module
    from elgin_control.smartthings import SmartThingsClient

    async def fake_states(self):
        return {
            "login": "ok",
            "devices": [{
                "device": {
                    "endpoint_id": "smartthings:light-1",
                    "name": "Sala",
                    "provider": "smartthings",
                    "category": "light",
                },
                "state": {"power": True, "source": "smartthings", "category": "light"},
            }],
        }

    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "smartthings_token", "smartthings-secret")
    monkeypatch.setattr(settings, "cloud_username", None)
    monkeypatch.setattr(settings, "cloud_password", None)
    monkeypatch.setattr(api_module, "activity_store", ActivityStore(tmp_path / "events.db"))
    monkeypatch.setattr(SmartThingsClient, "read_all_states", fake_states)

    response = TestClient(app).get(
        "/api/cloud/state", headers={"Authorization": "Bearer test-secret"}
    )

    assert response.status_code == 200
    assert response.json()["devices"][0]["device"]["category"] == "light"


def test_device_alias_can_be_saved(monkeypatch, tmp_path) -> None:
    import elgin_control.api as api_module

    store = ActivityStore(tmp_path / "events.db")
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(api_module, "activity_store", store)

    response = TestClient(app).put(
        "/api/devices/smartthings%3Alight-1/preferences",
        headers={"Authorization": "Bearer test-secret"},
        json={"alias": "  Luz da sala  "},
    )

    assert response.status_code == 200
    assert store.list_device_aliases()["smartthings:light-1"] == "Luz da sala"


def test_family_login_creates_secure_session(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "family_password", "family-password")
    client = TestClient(app, base_url="https://testserver")

    login = client.post("/api/auth/login", json={"password": "family-password"})

    assert login.status_code == 200
    cookie = login.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=strict" in cookie
    assert client.get("/api/auth/session").json() == {"authenticated": True}


def test_family_login_rejects_wrong_password(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "family_password", "family-password")
    response = TestClient(app, base_url="https://testserver").post(
        "/api/auth/login", json={"password": "wrong"}
    )
    assert response.status_code == 401


def test_browser_guards_and_password_validation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "family_password", "Senha com acentuação")
    monkeypatch.setattr(settings, "api_token", "test-secret")
    client = TestClient(app, base_url="https://panel.test")
    response = client.get("/")
    assert "'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    login = "/api/auth/login"
    password = {"password": settings.family_password}
    blocked = client.post(login, json=password, headers={"Origin": "https://other.test"})
    assert blocked.status_code == 403
    assert blocked.headers["Cache-Control"] == "no-store"
    invalid = client.post(login, json={"password": "secret-value" * 30})
    assert invalid.status_code == 422
    assert "secret-value" not in invalid.text
    assert client.post(login, json=password, headers={"Origin": "https://panel.test"}).status_code == 200
    assert client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/auth/session").json()["authenticated"]


def test_power_accepts_public_origin_when_proxy_replaces_host(monkeypatch, tmp_path) -> None:
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    public_origin = "https://panel.example.test"
    monkeypatch.setattr(settings, "public_origin", public_origin)
    monkeypatch.setattr(settings, "family_password", "family-password")
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "read_only", False)
    monkeypatch.setattr(api_module, "activity_store", ActivityStore(tmp_path / "events.db"))
    provider = AsyncMock(return_value={
        "device": {"name": "Ar"}, "after": {"power": True}, "confirmed": True,
    })
    monkeypatch.setattr(api_module, "_set_power_by_provider", provider)
    client = TestClient(app, base_url="https://internal-service.test")
    same_origin = {"Origin": public_origin, "Sec-Fetch-Site": "same-origin"}
    assert client.post("/api/auth/login", headers=same_origin, json={"password": "family-password"}).status_code == 200
    path = "/api/cloud/power"
    command = {"device_id": "ac", "value": True}
    untrusted = {"Origin": "https://other.test", "X-Forwarded-Host": "other.test"}
    assert client.post(path, headers=untrusted, json=command).status_code == 403
    assert client.post(path, headers={**same_origin, "Sec-Fetch-Site": "cross-site"}, json=command).status_code == 403
    provider.assert_not_awaited()
    assert client.post(path, headers=same_origin, json=command).status_code == 200
    provider.assert_awaited_once_with("ac", True)


def test_lan_diagnostics_require_an_allowed_private_address(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "diagnostic_targets", ("192.168.10.2", "192.0.2.1"))
    probe = AsyncMock(return_value=SimpleNamespace(to_dict=lambda: {"ok": True}))
    monkeypatch.setattr(api_module, "diagnose", probe)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-secret"}
    path = "/api/devices/diagnose"
    for address in ("192.168.10.3", "192.0.2.1"):
        assert client.post(path, params={"ip": address}, headers=headers).status_code == 403
    probe.assert_not_awaited()
    assert client.post(path, params={"ip": "192.168.10.2"}, headers=headers).json() == {"ok": True}
    probe.assert_awaited_once_with("192.168.10.2", mac=None, timeout=settings.probe_timeout)


def test_oauth_callback_is_bound_to_the_browser_that_started_it(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    monkeypatch.setattr(settings, "api_token", "test-secret")
    exchange = AsyncMock()
    monkeypatch.setattr(api_module, "_smartthings_oauth_manager", lambda: SimpleNamespace(
        authorization_url=lambda: "https://example.test/authorize?state=expected",
        exchange_code=exchange,
    ))
    client = TestClient(app, base_url="https://panel.test")
    callback = "/api/smartthings/oauth/callback"
    params = {"state": "expected", "code": "test-code"}
    assert client.get(callback, params=params).status_code == 400
    start = client.get("/api/smartthings/oauth/start", follow_redirects=False,
                       headers={"Authorization": "Bearer test-secret"})
    assert start.status_code == 302
    assert "SameSite=lax" in start.headers["Set-Cookie"]
    assert client.get(callback, params={**params, "state": "different"}).status_code == 400
    exchange.assert_not_awaited()
    assert client.get(callback, params=params, follow_redirects=False).status_code == 303
    exchange.assert_awaited_once_with("test-code", "expected")
    assert client.get(callback, params=params).status_code == 400


def test_lights_scope_and_api_payload_omit_provider_metadata(monkeypatch, tmp_path) -> None:
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "cloud_username", "aux-test")
    monkeypatch.setattr(settings, "cloud_password", "aux-test")
    monkeypatch.setattr(api_module, "_smartthings_available", lambda: True)
    monkeypatch.setattr(api_module, "activity_store", ActivityStore(tmp_path / "events.db"))
    aux = AsyncMock()
    monkeypatch.setattr(api_module, "_read_aux_states", aux)
    smartthings = AsyncMock(return_value={"devices": [{
        "device": {"endpoint_id": "light", "name": "Luz", "mac": "internal"},
        "state": {"power": True, "raw_state": {"internal": True}},
    }]})
    monkeypatch.setattr(api_module, "_read_smartthings_states", smartthings)
    reply = TestClient(app).get(
        "/api/cloud/state?scope=lights", headers={"Authorization": "Bearer test-secret"},
    )
    assert reply.status_code == 200
    assert reply.json()["devices"] == [{"device": {"endpoint_id": "light", "name": "Luz"}, "state": {"power": True}}]
    aux.assert_not_awaited()
    smartthings.assert_awaited_once_with("lights")


def test_smartthings_plan_block_preserves_elgin_refresh(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module
    from elgin_control.smartthings import SmartThingsHTTPError

    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "cloud_username", "aux-test")
    monkeypatch.setattr(settings, "cloud_password", "aux-test")
    monkeypatch.setattr(api_module, "activity_store", ActivityStore(tmp_path / "events.db"))
    monkeypatch.setattr(api_module, "_smartthings_available", lambda: True)
    samsung = AsyncMock(side_effect=SmartThingsHTTPError(402))
    monkeypatch.setattr(api_module, "_read_smartthings_states", samsung)
    aux = AsyncMock(return_value={"devices": [{
        "device": {"endpoint_id": "ac", "name": "Ar"}, "state": {"power": True},
    }]})
    monkeypatch.setattr(api_module, "_read_aux_states", aux)
    client = TestClient(app, headers={"Authorization": "Bearer test-secret"})
    reply = client.get("/api/cloud/state")
    assert reply.headers["X-SmartThings-Plan"] == "blocked"
    assert "402" in reply.json()["provider_errors"]["smartthings"]
    assert "X-SmartThings-Reconnect" not in reply.headers
    assert client.get("/api/cloud/state?scope=elgin").json()["devices"] == reply.json()["devices"]
    samsung.assert_awaited_once_with("all")
    assert "402" in client.get("/api/cloud/state?scope=lights").json()["detail"]


def test_timer_does_not_execute_long_after_due_time(monkeypatch, tmp_path) -> None:
    import asyncio
    from datetime import datetime, timedelta, timezone
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    store = ActivityStore(tmp_path / "events.db")
    monkeypatch.setattr(api_module, "activity_store", store)
    monkeypatch.setattr(settings, "read_only", False)
    send_power = AsyncMock()
    monkeypatch.setattr(api_module, "_set_power_by_provider", send_power)
    timer = store.create_timer("ac", "Ar", True, datetime.now(timezone.utc) - timedelta(minutes=6))
    asyncio.run(api_module._execute_timer(timer["id"]))
    assert store.get_timer(timer["id"])["status"] == "failed"
    send_power.assert_not_awaited()


def test_climate_endpoint_validates_temperature(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).post(
        "/api/cloud/climate",
        headers={"Authorization": "Bearer test-secret"},
        json={"device_id": "device-1", "temperature": 15.5},
    )
    assert response.status_code == 422


def test_climate_endpoint_requires_a_value(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).post(
        "/api/cloud/climate",
        headers={"Authorization": "Bearer test-secret"},
        json={"device_id": "device-1"},
    )
    assert response.status_code == 422


def test_power_endpoint_requires_device_id(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).post(
        "/api/cloud/power",
        headers={"Authorization": "Bearer test-secret"},
        json={"value": True},
    )
    assert response.status_code == 422


def test_feature_endpoint_rejects_unknown_feature(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_token", "test-secret")
    response = TestClient(app).post(
        "/api/cloud/feature",
        headers={"Authorization": "Bearer test-secret"},
        json={"device_id": "device-1", "feature": "unknown", "value": True},
    )
    assert response.status_code == 422


def test_samsung_display_route_dispatches_and_records_confirmation(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    store = ActivityStore(tmp_path / "events.db")
    monkeypatch.setattr(api_module, "activity_store", store)
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "read_only", False)
    provider = AsyncMock(return_value={
        "device": {"name": "Ar Samsung"}, "after": {"display": False}, "confirmed": True,
    })
    monkeypatch.setattr(api_module, "_smartthings_client", lambda: SimpleNamespace(
        set_display_confirmed=provider,
    ))
    response = TestClient(app).post(
        "/api/cloud/feature", headers={"Authorization": "Bearer test-secret"},
        json={"device_id": "smartthings:ac", "feature": "display", "value": False},
    )

    assert response.status_code == 200
    provider.assert_awaited_once_with("ac", False)
    assert store.list_events("smartthings:ac")[0]["summary"] == "Visor apagado"


def test_light_level_requires_auth_and_records_only_confirmed_changes(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import elgin_control.api as api_module

    store = ActivityStore(tmp_path / "events.db")
    monkeypatch.setattr(api_module, "activity_store", store)
    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "read_only", False)
    result = {"device": {"name": "Luz"}, "after": {"level": 45}, "confirmed": False}
    provider = AsyncMock(return_value=result)
    monkeypatch.setattr(api_module, "_smartthings_client", lambda: SimpleNamespace(
        set_level_confirmed=provider,
    ))
    client = TestClient(app)
    path = "/api/cloud/light-level"
    headers = {"Authorization": "Bearer test-secret"}
    command = {"device_id": "smartthings:light", "value": 45}

    assert client.post(path, json=command).status_code == 401
    assert client.post(path, json={**command, "value": 101}, headers=headers).status_code == 422
    provider.assert_not_awaited()
    assert client.post(path, json=command, headers=headers).status_code == 504
    assert store.list_events("smartthings:light") == []
    result["confirmed"] = True
    assert client.post(path, json=command, headers=headers).status_code == 200
    provider.assert_awaited_with("light", 45)
    assert store.list_events("smartthings:light")[0]["details"] == {"level": 45}


def test_timer_can_be_created_listed_and_cancelled(monkeypatch, tmp_path) -> None:
    import elgin_control.api as api_module

    monkeypatch.setattr(settings, "api_token", "test-secret")
    monkeypatch.setattr(settings, "read_only", False)
    monkeypatch.setattr(api_module, "activity_store", ActivityStore(tmp_path / "events.db"))
    headers = {"Authorization": "Bearer test-secret"}

    with TestClient(app) as client:
        created = client.post(
            "/api/timers",
            headers=headers,
            json={
                "device_id": "device-1",
                "device_name": "Quarto",
                "action": False,
                "delay_minutes": 60,
            },
        )
        assert created.status_code == 200
        timer_id = created.json()["timer"]["id"]

        listed = client.get("/api/timers?device_id=device-1", headers=headers)
        assert listed.json()["timers"][0]["status"] == "pending"

        cancelled = client.delete(f"/api/timers/{timer_id}", headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["cancelled"] is True
