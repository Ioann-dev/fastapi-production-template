import asyncio
import io
import logging
from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.logging import JsonFormatter
from app.db.session import get_session
from app.main import create_app
from tests.factories import make_settings


@pytest.fixture
def log_output() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    yield stream
    root.removeHandler(handler)


def test_request_id_is_generated_and_returned() -> None:
    response = TestClient(create_app(make_settings())).get("/health")

    assert len(response.headers["x-request-id"]) == 32


def test_valid_client_request_id_is_preserved() -> None:
    client = TestClient(create_app(make_settings()))

    response = client.get("/health", headers={"X-Request-ID": "trace-abc.123_XYZ"})

    assert response.headers["x-request-id"] == "trace-abc.123_XYZ"


@pytest.mark.parametrize("value", ["short", "has space in it!", "x" * 65, "a;b=c<d>e"])
def test_malformed_request_id_is_replaced(value: str) -> None:
    client = TestClient(create_app(make_settings()))

    response = client.get("/health", headers={"X-Request-ID": value})

    assert response.headers["x-request-id"] != value
    assert len(response.headers["x-request-id"]) == 32


def test_security_headers_are_set() -> None:
    client = TestClient(create_app(make_settings()))

    health = client.get("/health")
    auth = client.post("/api/v1/auth/login", json={})

    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["referrer-policy"] == "no-referrer"
    assert "cache-control" not in health.headers
    assert auth.headers["cache-control"] == "no-store"


def test_access_log_has_context_and_omits_query_string(log_output: io.StringIO) -> None:
    client = TestClient(create_app(make_settings()))

    client.get(
        "/health?token=should-not-be-logged&x=1",
        headers={"X-Request-ID": "req-abcdefgh"},
    )

    output = log_output.getvalue()
    assert '"event": "http_request"' in output
    assert '"path": "/health"' in output
    assert '"status": 200' in output
    assert '"request_id": "req-abcdefgh"' in output
    assert "should-not-be-logged" not in output


def test_unhandled_error_is_generic_logged_and_correlated(
    log_output: io.StringIO,
) -> None:
    app = create_app(make_settings())

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("db password=hunter2hunter2 at postgresql://u:pw123456@h/d")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/boom", headers={"X-Request-ID": "req-boom-0001"}
    )

    assert response.status_code == 500
    assert response.json()["error"]["message"] == "Internal server error."
    assert response.headers["x-request-id"] == "req-boom-0001"
    assert "hunter2" not in response.text
    logged = log_output.getvalue()
    assert "Unhandled exception" in logged
    assert "hunter2hunter2" not in logged
    assert "pw123456" not in logged


def test_authorization_header_never_reaches_logs(log_output: io.StringIO) -> None:
    client = TestClient(create_app(make_settings()))

    client.get(
        "/api/v1/users/me", headers={"Authorization": "Bearer eyJhbGciOi.payload.sig"}
    )

    assert "eyJhbGciOi" not in log_output.getvalue()


def test_json_log_format_is_the_default() -> None:
    assert Settings(_env_file=None).log_format == "json"


# --- readiness --------------------------------------------------------------


def test_readiness_times_out_instead_of_hanging() -> None:
    app = create_app(make_settings(readiness_timeout_seconds=0.2))
    session = AsyncMock()

    async def hang(*_: object, **__: object) -> None:
        await asyncio.sleep(10)

    session.execute.side_effect = hang

    async def fake_session():  # type: ignore[no-untyped-def]
        yield session

    app.dependency_overrides[get_session] = fake_session

    response = TestClient(app).get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert response.headers["cache-control"] == "no-store"


# --- docs exposure ---------------------------------------------------------

PROD = {
    "environment": Environment.PRODUCTION,
    "jwt_secret": "k9Qx2mVb7LpR4sTz8WnYc3HdFgJe6UaB",
    "database_url": "postgresql+asyncpg://svc:Zr7pQ2xK9@db.internal:5432/app",
}


def test_api_docs_are_disabled_in_production_by_default() -> None:
    client = TestClient(create_app(Settings(_env_file=None, **PROD)))

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_api_docs_can_be_enabled_explicitly_in_production() -> None:
    client = TestClient(create_app(Settings(_env_file=None, enable_docs=True, **PROD)))

    assert client.get("/openapi.json").status_code == 200


def test_api_docs_are_enabled_in_development() -> None:
    assert TestClient(create_app(make_settings())).get("/docs").status_code == 200


def test_production_requires_rate_limiting() -> None:
    with pytest.raises(ValueError, match="RATE_LIMIT"):
        Settings(_env_file=None, rate_limit_enabled=False, **PROD)
