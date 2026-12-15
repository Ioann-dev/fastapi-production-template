import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TaskStatus
from app.repositories.task import TaskRepository


async def test_create_populates_defaults(session: AsyncSession) -> None:
    task = await TaskRepository(session).create("Write release notes")

    assert isinstance(task.id, uuid.UUID)
    assert task.status is TaskStatus.PENDING
    assert task.created_at is not None
    assert task.updated_at is not None


async def test_get_returns_task_or_none(session: AsyncSession) -> None:
    repo = TaskRepository(session)
    task = await repo.create("Review pull request")

    assert (await repo.get(task.id)) is task
    assert await repo.get(uuid.uuid4()) is None


async def test_list_filters_by_status_and_paginates(session: AsyncSession) -> None:
    repo = TaskRepository(session)
    await repo.create("A")
    await repo.create("B", TaskStatus.DONE)
    await repo.create("C", TaskStatus.DONE)

    done = await repo.list(status=TaskStatus.DONE)
    assert {t.title for t in done} == {"B", "C"}
    assert len(await repo.list(limit=2)) == 2
    assert len(await repo.list(limit=2, offset=2)) == 1


async def test_update_status_changes_updated_at(session: AsyncSession) -> None:
    repo = TaskRepository(session)
    task = await repo.create("Deploy staging")
    # now() is fixed per transaction, so backdate to make the change observable.
    await session.execute(
        text("UPDATE tasks SET updated_at = now() - interval '1 hour'")
    )
    await session.refresh(task)
    before = task.updated_at

    updated = await repo.update_status(task, TaskStatus.IN_PROGRESS)

    assert updated.status is TaskStatus.IN_PROGRESS
    assert updated.updated_at > before


async def test_delete_removes_task(session: AsyncSession) -> None:
    repo = TaskRepository(session)
    task = await repo.create("Temporary")
    task_id = task.id

    await repo.delete(task)

    assert await repo.get(task_id) is None


@pytest.mark.parametrize("title", ["", "   "])
async def test_blank_title_violates_check_constraint(
    session: AsyncSession, title: str
) -> None:
    with pytest.raises(IntegrityError):
        await TaskRepository(session).create(title)


async def test_invalid_status_violates_check_constraint(
    session: AsyncSession,
) -> None:
    with pytest.raises(IntegrityError):
        await session.execute(
            text("INSERT INTO tasks (title, status) VALUES ('x', 'archived')")
        )
