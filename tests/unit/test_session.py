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


def _request(session: AsyncMock) -> tuple[MagicMock, MagicMock]:
    factory = MagicMock()
    context = factory.return_value
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=False)
    request = MagicMock()
    request.app.state.session_factory = factory
    return request, context


async def test_session_is_never_committed_by_the_dependency() -> None:
    """Commits belong to the service layer; the dependency only scopes lifetime."""
    session = AsyncMock()
    request, context = _request(session)
    gen = get_session(request)

    assert await anext(gen) is session
    with pytest.raises(StopAsyncIteration):
        await anext(gen)

    session.commit.assert_not_awaited()
    context.__aexit__.assert_awaited_once()  # session closed (rolls back if open)


async def test_session_is_closed_when_the_handler_fails() -> None:
    session = AsyncMock()
    request, context = _request(session)
    gen = get_session(request)
    await anext(gen)

    with pytest.raises(ValueError, match="boom"):
        await gen.athrow(ValueError("boom"))

    session.commit.assert_not_awaited()
    context.__aexit__.assert_awaited_once()
