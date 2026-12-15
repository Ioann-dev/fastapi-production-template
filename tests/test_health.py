from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body) == {"status", "service", "version", "environment"}


def test_health_reflects_settings_override() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        name="demo", environment="production"
    )

    body = TestClient(app).get("/health").json()

    assert body["service"] == "demo"
    assert body["environment"] == "production"


def test_settings_read_from_env(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENVIRONMENT", "staging")
    assert Settings().environment == "staging"
