"""Engine, session factory and the request-scoped session dependency."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Build the pooled async engine. No connection is opened until first use."""
    return create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=1800,  # avoid connections killed by idle timeouts
        hide_parameters=True,  # keep bound values (emails, hashes) out of errors
        pool_pre_ping=True,  # transparently replace stale connections
        connect_args={"timeout": settings.db_connect_timeout},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield one session per request.

    The session never commits on its own: services commit explicitly through
    their unit of work, so a successful response always follows a successful
    commit. Leaving the block closes the session, which rolls back anything
    still open (for example after an unhandled exception).
    """
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session
