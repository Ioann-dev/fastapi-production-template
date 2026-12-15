import httpx2 as httpx
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
async def make_client(test_database_url: str):
    clients: list[httpx.AsyncClient] = []
    apps = []

    def _make(url: str) -> httpx.AsyncClient:
        app = create_app(Settings(database_url=url, db_connect_timeout=1))
        apps.append(app)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.aclose()
    for app in apps:
        await app.state.engine.dispose()


async def test_ready_when_database_is_up(make_client, test_database_url: str) -> None:
    response = await make_client(test_database_url).get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_ready_returns_503_without_leaking_details(
    make_client, test_database_url: str
) -> None:
    # Same server, wrong port: connection is refused quickly.
    dead = make_url(test_database_url).set(port=1, password="placeholder-secret")
    response = await make_client(dead.render_as_string(hide_password=False)).get(
        "/health/ready"
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert "placeholder-secret" not in response.text
    assert "localhost" not in response.text
