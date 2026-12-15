"""Shared unit-of-work helper: commit explicitly and translate DB failures."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.exc import (
    IntegrityError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
)
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    AppError,
    ConflictError,
    DatabaseError,
    ServiceUnavailableError,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def unit_of_work(session: AsyncSession, *, write: bool) -> AsyncIterator[None]:
    """Run a block as one transaction and translate database failures.

    Services own commits. Committing here, before the route returns, means a
    failed commit becomes an error response instead of surfacing after a
    success status was already decided. Any failure rolls back first.
    """
    try:
        yield
        if write:
            await session.commit()
    except AppError:
        await session.rollback()
        raise
    except IntegrityError as exc:
        await session.rollback()
        logger.warning("Constraint violation: %s", type(exc.orig).__name__)
        raise ConflictError("The change violates a data constraint.") from exc
    # asyncpg raises plain OSError / TimeoutError when a connection cannot be
    # opened (refused, unreachable, timed out); SQLAlchemy does not wrap them.
    except (
        OperationalError,
        InterfaceError,
        PoolTimeoutError,
        OSError,
        TimeoutError,
    ) as exc:
        await session.rollback()
        logger.error("Database unavailable: %s", type(exc).__name__)
        raise ServiceUnavailableError("Database is unavailable.") from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        logger.exception("Unexpected database error")
        raise DatabaseError("Database operation failed.") from exc
