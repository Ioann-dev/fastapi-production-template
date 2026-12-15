import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Task, TaskStatus


class TaskRepository:
    """Typed persistence operations for tasks.

    The repository flushes but never commits: transaction boundaries belong to
    the caller (the request-scoped session dependency).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, title: str, status: TaskStatus = TaskStatus.PENDING) -> Task:
        task = Task(title=title, status=status)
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
        limit: int = 50,
        offset: int = 0,
    ) -> list[Task]:
        stmt = select(Task).order_by(Task.created_at.desc(), Task.id).limit(limit)
        stmt = stmt.offset(offset)
        if status is not None:
            stmt = stmt.where(Task.status == status)
        return list((await self._session.scalars(stmt)).all())

    async def update_status(self, task: Task, status: TaskStatus) -> Task:
        task.status = status
        await self._session.flush()
        await self._session.refresh(task)  # pick up the new updated_at
        return task

    async def delete(self, task: Task) -> None:
        await self._session.delete(task)
        await self._session.flush()
