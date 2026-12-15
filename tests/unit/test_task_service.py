import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from app.core.errors import (
    ConflictError,
    DatabaseError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.models import Task, TaskStatus
from app.schemas.task import TaskCreate, TaskUpdate
from app.services.task import TaskService


@pytest.fixture
def session() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def service(session: AsyncMock, repo: AsyncMock) -> TaskService:
    return TaskService(session, repo)


def _task() -> MagicMock:
    return MagicMock(spec=Task)


async def test_create_commits(service: TaskService, session, repo) -> None:
    repo.create.return_value = _task()

    await service.create(TaskCreate(title="Plan"))

    repo.create.assert_awaited_once_with("Plan", TaskStatus.PENDING)
    session.commit.assert_awaited_once()


async def test_get_missing_raises_not_found(service: TaskService, repo) -> None:
    repo.get.return_value = None

    with pytest.raises(NotFoundError):
        await service.get(uuid.uuid4())


async def test_update_missing_rolls_back_without_commit(
    service: TaskService, session, repo
) -> None:
    repo.get.return_value = None

    with pytest.raises(NotFoundError):
        await service.update(uuid.uuid4(), TaskUpdate(status=TaskStatus.DONE))

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


async def test_update_passes_only_supplied_fields(service: TaskService, repo) -> None:
    task = _task()
    repo.get.return_value = task

    await service.update(uuid.uuid4(), TaskUpdate(status=TaskStatus.DONE))

    repo.update.assert_awaited_once_with(task, title=None, status=TaskStatus.DONE)


async def test_delete_removes_existing_task(
    service: TaskService, session, repo
) -> None:
    task = _task()
    repo.get.return_value = task

    await service.delete(uuid.uuid4())

    repo.delete.assert_awaited_once_with(task)
    session.commit.assert_awaited_once()


async def test_list_returns_items_and_total(service: TaskService, repo) -> None:
    repo.list.return_value = [_task()]
    repo.count.return_value = 7

    items, total = await service.list(
        status=None,
        sort="created_at",
        order="desc",
        limit=1,
        offset=0,  # type: ignore[arg-type]
    )

    assert len(items) == 1
    assert total == 7


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (IntegrityError("s", {}, Exception("dup")), ConflictError),
        (OperationalError("s", {}, Exception("down")), ServiceUnavailableError),
        (ConnectionRefusedError("refused"), ServiceUnavailableError),
        (ProgrammingError("s", {}, Exception("bad sql")), DatabaseError),
    ],
)
async def test_commit_failure_is_translated_and_rolled_back(
    service: TaskService, session, repo, error, expected
) -> None:
    repo.create.return_value = _task()
    session.commit.side_effect = error

    with pytest.raises(expected):
        await service.create(TaskCreate(title="Plan"))

    session.rollback.assert_awaited_once()
