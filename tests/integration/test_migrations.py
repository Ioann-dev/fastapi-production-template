import asyncio

from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from tests.integration.conftest import _admin, _urls, alembic_config


async def _tables_and_indexes(url: str) -> tuple[set[str], set[str]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:

            def read(sync_conn):  # type: ignore[no-untyped-def]
                insp = inspect(sync_conn)
                tables = set(insp.get_table_names())
                indexes = (
                    {i["name"] for i in insp.get_indexes("tasks")}
                    if "tasks" in tables
                    else set()
                )
                return tables, indexes

            return await conn.run_sync(read)
    finally:
        await engine.dispose()


async def _version(url: str) -> str | None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            row = await conn.execute(text("SELECT version_num FROM alembic_version"))
            return row.scalar_one_or_none()
    finally:
        await engine.dispose()


def test_upgrade_and_downgrade_round_trip(test_database_url: str) -> None:
    # Use a separate database so the shared test schema stays untouched.
    admin_url, _, name = _urls()
    db = f"{name}_migrations"
    url = make_url(test_database_url).set(database=db)
    url_str = url.render_as_string(hide_password=False)
    drop = f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)'
    asyncio.run(_admin(admin_url, drop, f'CREATE DATABASE "{db}"'))
    try:
        cfg = alembic_config(url_str)

        command.upgrade(cfg, "head")
        tables, indexes = asyncio.run(_tables_and_indexes(url_str))
        assert "tasks" in tables
        assert {"ix_tasks_status", "ix_tasks_created_at"} <= indexes
        assert asyncio.run(_version(url_str)) == "0001"

        command.downgrade(cfg, "base")
        tables, _ = asyncio.run(_tables_and_indexes(url_str))
        assert "tasks" not in tables
        assert asyncio.run(_version(url_str)) is None

        command.upgrade(cfg, "head")  # re-applies cleanly
        assert "tasks" in asyncio.run(_tables_and_indexes(url_str))[0]
    finally:
        asyncio.run(_admin(admin_url, drop))
