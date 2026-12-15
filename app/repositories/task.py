import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Task, TaskStatus
from app.schemas.task import SortOrder, TaskSortField


class TaskRepository:
    """Typed persistence operations for tasks.

    The repository flushes but never commits: transaction boundaries belong to
    the caller (the request-scoped session dependency).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        title: str,
        status: TaskStatus = TaskStatus.PENDING,
        owner_id: uuid.UUID | None = None,
    ) -> Task:
        task = Task(title=title, status=status, owner_id=owner_id)
        self._session.add(task)
        await self._session.flush()
        await self._session.refresh(task)  # load server-generated timestamps
        return task

    async def get(self, task_id: uuid.UUID) -> Task | None:
        return await self._session.get(Task, task_id)

    async def list(
        self,
        *,
        status: TaskStatus | None = None,
        owner_id: uuid.UUID | None = None,
        sort: TaskSortField = TaskSortField.CREATED_AT,
        order: SortOrder = SortOrder.DESC,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Task]:
        column = getattr(Task, sort.value)  # safe: sort is an allowlisted enum
        primary = column.asc() if order is SortOrder.ASC else column.desc()
        # The unique id as final tie-breaker keeps pagination stable.
        stmt = select(Task).order_by(primary, Task.id).limit(limit).offset(offset)
        if status is not None:
            stmt = stmt.where(Task.status == status)
        if owner_id is not None:
            stmt = stmt.where(Task.owner_id == owner_id)
        return list((await self._session.scalars(stmt)).all())

    async def count(
        self,
        *,
        status: TaskStatus | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(Task)
        if status is not None:
            stmt = stmt.where(Task.status == status)
        if owner_id is not None:
            stmt = stmt.where(Task.owner_id == owner_id)
        return (await self._session.scalar(stmt)) or 0

    async def update(
        self, task: Task, *, title: str | None = None, status: TaskStatus | None = None
    ) -> Task:
        if title is not None:
            task.title = title
        if status is not None:
            task.status = status
        await self._session.flush()
        await self._session.refresh(task)  # pick up the new updated_at
        return task

    async def update_status(self, task: Task, status: TaskStatus) -> Task:
        task.status = status
        await self._session.flush()
        await self._session.refresh(task)  # pick up the new updated_at
        return task

    async def delete(self, task: Task) -> None:
        await self._session.delete(task)
        await self._session.flush()
