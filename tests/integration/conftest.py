"""Fixtures for tests that talk to a real PostgreSQL server.

Tests never touch the development database. A dedicated database
("<name>_test") is created on the same server, migrated with Alembic, and
dropped again at the end of the session. Each test runs inside a transaction
that is rolled back, so tests stay isolated and fast.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.config import Settings
from app.main import create_app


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
        pytest.skip(f"PostgreSQL is not reachable ({type(exc).__name__})")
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
async def api(test_database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client bound to the full app, backed by the disposable test database."""
    app = create_app(Settings(database_url=test_database_url))
    async with app.state.engine.begin() as conn:
        await conn.execute(text("TRUNCATE tasks"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        client.app = app  # type: ignore[attr-defined]
        yield client
    await app.state.engine.dispose()
