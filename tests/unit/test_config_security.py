import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Environment, Settings
from app.main import create_app
from tests.factories import TEST_JWT_SECRET, make_settings

STRONG = {
    "environment": Environment.PRODUCTION,
    "jwt_secret": "k9Qx2mVb7LpR4sTz8WnYc3HdFgJe6UaB",
    "database_url": "postgresql+asyncpg://svc:Zr7pQ2xK9@db.internal:5432/app",
    "argon2_time_cost": 3,
    "argon2_memory_cost_kib": 65536,
    "argon2_parallelism": 4,
}


def _production(**overrides: object) -> Settings:
    return Settings(_env_file=None, **{**STRONG, **overrides})  # type: ignore[arg-type]


def test_strong_production_settings_are_accepted() -> None:
    assert _production().environment is Environment.PRODUCTION


@pytest.mark.parametrize(
    "overrides",
    [
        {"jwt_secret": "change-me-development-only-jwt-secret-value"},
        {"jwt_secret": "short"},
        {"jwt_secret": "placeholder-" + "x" * 40},
        {"database_url": "postgresql+asyncpg://app_user:change_me@db/app"},
        {"cors_allow_origins": ["*"]},
        {"debug": True},
        {"argon2_memory_cost_kib": 8},
    ],
    ids=[
        "default-secret",
        "short-secret",
        "placeholder",
        "db",
        "cors",
        "debug",
        "argon2",
    ],
)
def test_unsafe_production_settings_are_rejected(overrides: dict) -> None:
    with pytest.raises(ValidationError, match="Unsafe production configuration"):
        _production(**overrides)


def test_development_allows_placeholder_secret() -> None:
    assert Settings(_env_file=None).environment is Environment.DEVELOPMENT


def test_secret_is_not_leaked_by_repr() -> None:
    assert TEST_JWT_SECRET not in repr(make_settings())


def _preflight(client: TestClient, origin: str):  # type: ignore[no-untyped-def]
    return client.options(
        "/api/v1/tasks",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )


def test_cors_is_disabled_by_default() -> None:
    client = TestClient(create_app(make_settings()))

    response = _preflight(client, "https://app.example.com")

    assert "access-control-allow-origin" not in response.headers


def test_cors_allows_only_configured_origins() -> None:
    client = TestClient(
        create_app(make_settings(cors_allow_origins=["https://app.example.com"]))
    )

    allowed = _preflight(client, "https://app.example.com")
    denied = _preflight(client, "https://evil.example.org")

    assert allowed.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "access-control-allow-credentials" not in allowed.headers
    assert "access-control-allow-origin" not in denied.headers


@pytest.mark.parametrize("secret", ["", "short-secret"])
def test_short_or_empty_jwt_secret_is_rejected_in_every_environment(
    secret: str,
) -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(_env_file=None, jwt_secret=secret)
