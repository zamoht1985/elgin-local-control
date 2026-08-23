from fastapi.testclient import TestClient

from elgin_control.api import app, settings


def test_control_panel_is_served() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Elgin Local Control" in response.text
    assert 'id="gauge"' in response.text
    assert 'id="device-list"' in response.text
    assert 'class="panel hero device-detail" hidden' in response.text
    assert "Ajustes de clima" in response.text
    assert "@media(max-width:520px)" in response.text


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
