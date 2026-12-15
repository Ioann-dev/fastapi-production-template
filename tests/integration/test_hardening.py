import asyncio
import io
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.logging import JsonFormatter
from app.main import create_app
from tests.factories import PASSWORD, make_settings
from tests.integration.conftest import authed_client, login

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"


@pytest.fixture
async def strict(
    app: FastAPI, test_database_url: str
) -> AsyncIterator[Callable[..., httpx.AsyncClient]]:
    """Factory for clients of an app with tight limits (same clean database)."""
    made: list[tuple[FastAPI, httpx.AsyncClient]] = []

    def _make(**overrides: Any) -> httpx.AsyncClient:
        application = create_app(
            make_settings(database_url=test_database_url, **overrides)
        )
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        )
        made.append((application, client))
        client.app = application  # type: ignore[attr-defined]
        return client

    yield _make
    for application, client in made:
        await client.aclose()
        await application.state.engine.dispose()


async def _sql(app: FastAPI, sql: str, **params: object) -> Any:
    async with app.state.engine.begin() as conn:
        result = await conn.execute(text(sql), params)
        return result.fetchall() if result.returns_rows else None


def _login_body(email: str = "alice@example.com", password: str = PASSWORD) -> dict:
    return {"email": email, "password": password}


# --- rate limiting -----------------------------------------------------------


async def test_login_is_rate_limited_per_client(strict) -> None:
    client = strict(rate_limit_login_per_minute=3)

    codes = [
        (await client.post(f"{AUTH}/login", json=_login_body())).status_code
        for _ in range(5)
    ]
    blocked = await client.post(f"{AUTH}/login", json=_login_body())

    assert codes == [401, 401, 401, 429, 429]
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= 60
    assert blocked.headers["cache-control"] == "no-store"


async def test_register_and_refresh_are_rate_limited(strict) -> None:
    client = strict(rate_limit_register_per_minute=2, rate_limit_refresh_per_minute=2)

    registers = [
        (
            await client.post(
                f"{AUTH}/register",
                json={"email": f"user{i}@example.com", "password": PASSWORD},
            )
        ).status_code
        for i in range(3)
    ]
    refreshes = [
        (
            await client.post(f"{AUTH}/refresh", json={"refresh_token": "x" * 20})
        ).status_code
        for _ in range(3)
    ]

    assert registers == [201, 201, 429]
    assert refreshes == [401, 401, 429]


async def test_rate_limit_can_be_disabled(strict) -> None:
    client = strict(rate_limit_enabled=False, rate_limit_login_per_minute=1)

    codes = {
        (await client.post(f"{AUTH}/login", json=_login_body())).status_code
        for _ in range(4)
    }

    assert codes == {401}


async def test_spoofed_forwarded_header_does_not_bypass_the_limit(strict) -> None:
    client = strict(rate_limit_login_per_minute=2)  # trusted_proxy_count = 0

    codes = [
        (
            await client.post(
                f"{AUTH}/login",
                json=_login_body(),
                headers={"X-Forwarded-For": f"9.9.9.{i}"},
            )
        ).status_code
        for i in range(4)
    ]

    assert codes == [401, 401, 429, 429]


async def test_trusted_proxy_header_separates_clients(strict) -> None:
    client = strict(rate_limit_login_per_minute=1, trusted_proxy_count=1)

    def post(ip: str):  # type: ignore[no-untyped-def]
        return client.post(
            f"{AUTH}/login", json=_login_body(), headers={"X-Forwarded-For": ip}
        )

    assert (await post("198.51.100.1")).status_code == 401
    assert (await post("198.51.100.1")).status_code == 429
    assert (await post("198.51.100.2")).status_code == 401  # different client


async def test_normal_endpoints_are_not_rate_limited(strict, new_client) -> None:
    client = strict(rate_limit_login_per_minute=1)

    codes = {(await client.get("/health")).status_code for _ in range(20)}

    assert codes == {200}


# --- account lockout --------------------------------------------------------


async def test_account_locks_after_repeated_failures(
    strict, api: httpx.AsyncClient, app: FastAPI
) -> None:
    client = strict(login_max_failures=3, login_lockout_minutes=15)
    bad = [
        await client.post(
            f"{AUTH}/login", json=_login_body(password="wrong-password-1")
        )
        for _ in range(3)
    ]
    row = (await _sql(app, "SELECT failed_login_count, locked_until FROM users"))[0]

    correct_while_locked = await client.post(f"{AUTH}/login", json=_login_body())

    assert [r.status_code for r in bad] == [401, 401, 401]
    assert row.locked_until is not None
    assert row.failed_login_count == 0  # counter restarts for the next period
    assert correct_while_locked.status_code == 401
    # A locked account is indistinguishable from a wrong password.
    assert correct_while_locked.json() == bad[0].json()


async def test_lock_expires_and_success_resets_counter(
    strict, api: httpx.AsyncClient, app: FastAPI
) -> None:
    client = strict(login_max_failures=3)
    for _ in range(3):
        await client.post(
            f"{AUTH}/login", json=_login_body(password="wrong-password-1")
        )
    await _sql(app, "UPDATE users SET locked_until = now() - interval '1 second'")

    ok = await client.post(f"{AUTH}/login", json=_login_body())

    assert ok.status_code == 200
    row = (await _sql(app, "SELECT failed_login_count, locked_until FROM users"))[0]
    assert (row.failed_login_count, row.locked_until) == (0, None)


async def test_successful_login_clears_partial_failures(
    strict, api: httpx.AsyncClient, app: FastAPI
) -> None:
    client = strict(login_max_failures=3)
    for _ in range(2):
        await client.post(
            f"{AUTH}/login", json=_login_body(password="wrong-password-1")
        )

    await client.post(f"{AUTH}/login", json=_login_body())
    await client.post(f"{AUTH}/login", json=_login_body(password="wrong-password-1"))

    count = (await _sql(app, "SELECT failed_login_count FROM users"))[0][0]
    assert count == 1  # restarted from zero after the success, not 3


async def test_concurrent_guesses_cannot_bypass_the_counter(
    strict, api: httpx.AsyncClient, app: FastAPI
) -> None:
    client = strict(login_max_failures=3)

    await asyncio.gather(
        *(
            client.post(f"{AUTH}/login", json=_login_body(password="wrong-password-1"))
            for _ in range(9)
        )
    )

    row = (await _sql(app, "SELECT failed_login_count, locked_until FROM users"))[0]
    assert row.locked_until is not None
    assert (await client.post(f"{AUTH}/login", json=_login_body())).status_code == 401


async def test_unknown_email_creates_no_state(strict, app: FastAPI) -> None:
    client = strict(login_max_failures=1)

    response = await client.post(f"{AUTH}/login", json=_login_body("ghost@example.com"))

    assert response.status_code == 401
    assert await _sql(app, "SELECT count(*) FROM users") == [(0,)]


async def test_lockout_does_not_touch_updated_at(
    strict, api: httpx.AsyncClient, app: FastAPI
) -> None:
    before = (await _sql(app, "SELECT updated_at FROM users"))[0][0]
    client = strict(login_max_failures=3)

    await client.post(f"{AUTH}/login", json=_login_body(password="wrong-password-1"))

    assert (await _sql(app, "SELECT updated_at FROM users"))[0][0] == before


# --- immediate access-token revocation --------------------------------------


async def _tokens(client: httpx.AsyncClient) -> dict:
    return await login(client, "alice@example.com")


def _auth(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def test_logout_revokes_access_token_immediately(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    tokens = await _tokens(anon)
    assert (await anon.get(ME, headers=_auth(tokens))).status_code == 200

    await anon.post(f"{AUTH}/logout", json={"refresh_token": tokens["refresh_token"]})

    assert (await anon.get(ME, headers=_auth(tokens))).status_code == 401


async def test_logout_leaves_other_sessions_alone(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    laptop, phone = await _tokens(anon), await _tokens(anon)

    await anon.post(f"{AUTH}/logout", json={"refresh_token": laptop["refresh_token"]})

    assert (await anon.get(ME, headers=_auth(laptop))).status_code == 401
    assert (await anon.get(ME, headers=_auth(phone))).status_code == 200


async def test_rotation_keeps_the_session_alive(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    tokens = await _tokens(anon)

    rotated = (
        await anon.post(
            f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
    ).json()

    assert (await anon.get(ME, headers=_auth(rotated))).status_code == 200
    assert (
        await anon.get(ME, headers=_auth(tokens))
    ).status_code == 200  # same session


async def test_replay_detection_revokes_access_tokens(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    tokens = await _tokens(anon)
    rotated = (
        await anon.post(
            f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
    ).json()

    await anon.post(f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert (await anon.get(ME, headers=_auth(rotated))).status_code == 401


async def test_expired_session_invalidates_access_token(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, app: FastAPI
) -> None:
    tokens = await _tokens(anon)
    await _sql(
        app, "UPDATE refresh_tokens SET expires_at = now() - interval '1 second'"
    )

    assert (await anon.get(ME, headers=_auth(tokens))).status_code == 401


# --- information hygiene ----------------------------------------------------


async def test_database_errors_do_not_contain_bound_parameters(app: FastAPI) -> None:
    """hide_parameters keeps emails and password hashes out of exception text."""
    insert = text("INSERT INTO users (email, password_hash) VALUES (:e, :h), (:e, :h)")
    async with app.state.session_factory() as session:
        with pytest.raises(IntegrityError) as caught:
            await session.execute(
                insert, {"e": "leaky@example.com", "h": "$argon2id$leaky-hash"}
            )

    assert "leaky@example.com" not in str(caught.value)
    assert "leaky-hash" not in str(caught.value)


async def test_secrets_never_appear_in_logs_during_auth_flows(
    new_client, app: FastAPI
) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        client = await authed_client(new_client, "alice@example.com")
        tokens = await login(client, "alice@example.com")
        await client.get(ME)
        await client.post(
            f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        await client.post(  # replay -> warning path
            f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        await client.post(
            f"{AUTH}/login", json=_login_body(password="a-wrong-password-xyz")
        )
        await client.post(
            f"{AUTH}/register",
            json={"email": "alice@example.com", "password": PASSWORD},
        )
    finally:
        root.removeHandler(handler)

    output = stream.getvalue()
    assert '"event": "http_request"' in output
    assert '"event": "refresh_reuse"' in output
    for secret in (
        PASSWORD,
        "a-wrong-password-xyz",
        tokens["access_token"],
        tokens["refresh_token"],
        "$argon2",
    ):
        assert secret not in output
