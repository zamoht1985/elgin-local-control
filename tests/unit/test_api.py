from fastapi.testclient import TestClient

from elgin_control.api import app, settings


def test_control_panel_is_served() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Elgin Local Control" in response.text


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
