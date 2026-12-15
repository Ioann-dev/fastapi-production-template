from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_readiness_503_when_database_unreachable() -> None:
    app = create_app(
        Settings(
            database_url="postgresql+asyncpg://u:placeholder-secret@127.0.0.1:1/db",
            db_connect_timeout=1,
        )
    )

    response = TestClient(app).get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert "placeholder-secret" not in response.text


def test_liveness_does_not_need_database() -> None:
    app = create_app(Settings(database_url="postgresql+asyncpg://u:p@127.0.0.1:1/db"))

    assert TestClient(app).get("/health").status_code == 200
