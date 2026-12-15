"""Business logic for tasks.

The service owns the unit of work: it commits explicitly, so a failed commit
becomes an error response instead of surfacing after a "success" was sent.
"""

import logging
import uuid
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
    NotFoundError,
    ServiceUnavailableError,
)
from app.models import Task, TaskStatus
from app.repositories.task import TaskRepository
from app.schemas.task import SortOrder, TaskCreate, TaskSortField, TaskUpdate

logger = logging.getLogger(__name__)


class TaskService:
    def __init__(self, session: AsyncSession, repository: TaskRepository) -> None:
        self._session = session
        self._repo = repository

    @asynccontextmanager
    async def _transaction(self, *, write: bool) -> AsyncIterator[None]:
        """Run a block as one transaction and translate database failures."""
        try:
            yield
            if write:
                await self._session.commit()
        except AppError:
            await self._session.rollback()
            raise
        except IntegrityError as exc:
            await self._session.rollback()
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
            await self._session.rollback()
            logger.error("Database unavailable: %s", type(exc).__name__)
            raise ServiceUnavailableError("Database is unavailable.") from exc
        except SQLAlchemyError as exc:
            await self._session.rollback()
            logger.exception("Unexpected database error")
            raise DatabaseError("Database operation failed.") from exc

    async def _get_or_404(self, task_id: uuid.UUID) -> Task:
        task = await self._repo.get(task_id)
        if task is None:
            raise NotFoundError("Task not found.", details={"id": str(task_id)})
        return task

    async def create(self, data: TaskCreate) -> Task:
        async with self._transaction(write=True):
            return await self._repo.create(data.title, data.status)

    async def get(self, task_id: uuid.UUID) -> Task:
        async with self._transaction(write=False):
            return await self._get_or_404(task_id)

    async def list(
        self,
        *,
        status: TaskStatus | None,
        sort: TaskSortField,
        order: SortOrder,
        limit: int,
        offset: int,
    ) -> tuple[list[Task], int]:
        async with self._transaction(write=False):
            items = await self._repo.list(
                status=status, sort=sort, order=order, limit=limit, offset=offset
            )
            return items, await self._repo.count(status=status)

    async def update(self, task_id: uuid.UUID, data: TaskUpdate) -> Task:
        async with self._transaction(write=True):
            task = await self._get_or_404(task_id)
            return await self._repo.update(task, title=data.title, status=data.status)

    async def delete(self, task_id: uuid.UUID) -> None:
        async with self._transaction(write=True):
            await self._repo.delete(await self._get_or_404(task_id))
