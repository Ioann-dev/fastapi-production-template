from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import Settings
from app.db.session import create_engine, get_session


def test_engine_uses_pool_settings() -> None:
    engine = create_engine(
        Settings(database_url="postgresql+asyncpg://u:p@h/db", db_pool_size=3)
    )

    assert engine.pool.size() == 3  # type: ignore[attr-defined]
    assert engine.dialect.driver == "asyncpg"


def _request(session: AsyncMock) -> MagicMock:
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    request = MagicMock()
    request.app.state.session_factory = factory
    return request


async def test_session_commits_on_success() -> None:
    session = AsyncMock()
    gen = get_session(_request(session))

    assert await anext(gen) is session
    with pytest.raises(StopAsyncIteration):
        await anext(gen)

    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


async def test_session_rolls_back_on_error() -> None:
    session = AsyncMock()
    gen = get_session(_request(session))
    await anext(gen)

    with pytest.raises(ValueError, match="boom"):
        await gen.athrow(ValueError("boom"))

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
