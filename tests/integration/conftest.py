"""Fixtures for tests that talk to a real PostgreSQL server.

Tests never touch the development database. A dedicated database
("<name>_test") is created on the same server, migrated with Alembic, and
dropped again at the end of the session. Each test runs inside a transaction
that is rolled back, so tests stay isolated and fast.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx2 as httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.cli import create_admin
from app.core.config import Settings
from app.main import create_app
from tests.factories import PASSWORD, make_settings


def _urls() -> tuple[str, str, str]:
    """Return (server admin URL, test database URL, test database name)."""
    base = make_url(Settings().database_url)
    test_url = os.environ.get("TEST_DATABASE_URL")
    test_url = (
        make_url(test_url) if test_url else base.set(database=f"{base.database}_test")
    )
    admin = test_url.set(database="postgres")
    return (
        admin.render_as_string(hide_password=False),
        test_url.render_as_string(hide_password=False),
        str(test_url.database),
    )


async def _admin(admin_url: str, *statements: str) -> None:
    engine = create_async_engine(
        admin_url,
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
        connect_args={"timeout": 3},
    )
    try:
        async with engine.connect() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))
    finally:
        await engine.dispose()


def alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="session")
def test_database_url() -> Iterator[str]:
    admin_url, test_url, name = _urls()
    drop = f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'
    try:
        asyncio.run(_admin(admin_url, drop, f'CREATE DATABASE "{name}"'))
    except Exception as exc:
        reason = f"PostgreSQL is not reachable ({type(exc).__name__})"
        if os.environ.get("REQUIRE_DATABASE") == "1":
            # CI sets this so a missing database fails the run instead of
            # silently skipping the integration tests.
            pytest.fail(reason, pytrace=False)
        pytest.skip(reason)
    command.upgrade(alembic_config(test_url), "head")
    yield test_url
    asyncio.run(_admin(admin_url, drop))


@pytest.fixture
async def session(test_database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        outer = await conn.begin()
        # Commits issued by code under test only release a savepoint.
        async with AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as s:
            yield s
        await outer.rollback()
    await engine.dispose()


@pytest.fixture
async def app(test_database_url: str) -> AsyncIterator[FastAPI]:
    """Full application bound to the disposable test database, emptied per test."""
    application = create_app(make_settings(database_url=test_database_url))
    async with application.state.engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, refresh_tokens, tasks"))
    yield application
    # Leave the shared test database empty for tests that use the rollback fixture.
    async with application.state.engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, refresh_tokens, tasks"))
    await application.state.engine.dispose()


@pytest.fixture
async def new_client(app: FastAPI) -> AsyncIterator[Callable[[], httpx.AsyncClient]]:
    clients: list[httpx.AsyncClient] = []

    def _new() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        clients.append(client)
        return client

    yield _new
    for client in clients:
        await client.aclose()


async def login(client: httpx.AsyncClient, email: str) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def authed_client(
    new_client: Callable[[], httpx.AsyncClient], email: str
) -> httpx.AsyncClient:
    """Register `email` through the public API and return a logged-in client."""
    client = new_client()
    response = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 201, response.text
    tokens = await login(client, email)
    client.headers["Authorization"] = f"Bearer {tokens['access_token']}"
    return client


@pytest.fixture
async def api(new_client: Callable[[], httpx.AsyncClient]) -> httpx.AsyncClient:
    """Client authenticated as the regular user alice@example.com."""
    return await authed_client(new_client, "alice@example.com")


@pytest.fixture
async def bob(new_client: Callable[[], httpx.AsyncClient]) -> httpx.AsyncClient:
    """Client authenticated as a second regular user."""
    return await authed_client(new_client, "bob@example.com")


@pytest.fixture
async def anon(new_client: Callable[[], httpx.AsyncClient]) -> httpx.AsyncClient:
    return new_client()


@pytest.fixture
async def admin(
    app: FastAPI, new_client: Callable[[], httpx.AsyncClient]
) -> httpx.AsyncClient:
    """Client authenticated as an administrator created through the operator CLI."""
    await create_admin(app.state.settings, "root@example.com", PASSWORD)
    client = new_client()
    tokens = await login(client, "root@example.com")
    client.headers["Authorization"] = f"Bearer {tokens['access_token']}"
    return client
