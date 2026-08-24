from fastapi.testclient import TestClient

from elgin_control.api import app, settings
from elgin_control.history import ActivityStore


def test_control_panel_is_served() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Elgin Local Control" in response.text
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
    assert response.text.count('id="power-action-label"') == 1
    assert "button { touch-action:manipulation" in response.text
    assert "grid-template-columns:64px minmax(0,1fr) 64px" in response.text
    assert "@media(max-width:520px)" in response.text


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
