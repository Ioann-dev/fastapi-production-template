from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.repositories.task import TaskRepository
from app.services.task import TaskService


def get_task_service(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TaskService:
    return TaskService(session, TaskRepository(session))


TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]
