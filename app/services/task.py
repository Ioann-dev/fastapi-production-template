"""Business logic for tasks, including ownership rules.

The service owns the unit of work (see app.services.transaction): it commits
explicitly, so a failed commit becomes an error response.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models import Task, TaskStatus, User, UserRole
from app.repositories.task import TaskRepository
from app.schemas.task import SortOrder, TaskCreate, TaskSortField, TaskUpdate
from app.services.transaction import unit_of_work


class TaskService:
    def __init__(self, session: AsyncSession, repository: TaskRepository) -> None:
        self._session = session
        self._repo = repository

    async def _get_or_404(self, task_id: uuid.UUID, actor: User) -> Task:
        """Fetch a task the actor may access.

        Another user's task is reported as 404, not 403, so ids of resources
        the caller does not own cannot be probed. Administrators can access all.
        """
        task = await self._repo.get(task_id)
        if task is None or not (
            actor.role is UserRole.ADMIN or task.owner_id == actor.id
        ):
            raise NotFoundError("Task not found.", details={"id": str(task_id)})
        return task

    async def create(self, data: TaskCreate, actor: User) -> Task:
        async with unit_of_work(self._session, write=True):
            return await self._repo.create(data.title, data.status, owner_id=actor.id)

    async def get(self, task_id: uuid.UUID, actor: User) -> Task:
        async with unit_of_work(self._session, write=False):
            return await self._get_or_404(task_id, actor)

    async def list(
        self,
        actor: User,
        *,
        status: TaskStatus | None,
        sort: TaskSortField,
        order: SortOrder,
        limit: int,
        offset: int,
    ) -> tuple[list[Task], int]:
        async with unit_of_work(self._session, write=False):
            # Administrators see every task; users only their own.
            owner_id = None if actor.role is UserRole.ADMIN else actor.id
            items = await self._repo.list(
                status=status,
                owner_id=owner_id,
                sort=sort,
                order=order,
                limit=limit,
                offset=offset,
            )
            return items, await self._repo.count(status=status, owner_id=owner_id)

    async def update(self, task_id: uuid.UUID, data: TaskUpdate, actor: User) -> Task:
        async with unit_of_work(self._session, write=True):
            task = await self._get_or_404(task_id, actor)
            return await self._repo.update(task, title=data.title, status=data.status)

    async def delete(self, task_id: uuid.UUID, actor: User) -> None:
        async with unit_of_work(self._session, write=True):
            await self._repo.delete(await self._get_or_404(task_id, actor))
