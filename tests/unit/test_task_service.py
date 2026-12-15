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
from app.models import Task, TaskStatus, User, UserRole
from app.schemas.task import SortOrder, TaskCreate, TaskSortField, TaskUpdate
from app.services.task import TaskService


def _user(role: UserRole = UserRole.USER) -> MagicMock:
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.role = role
    return user


def _task(owner: MagicMock | None = None) -> MagicMock:
    task = MagicMock(spec=Task)
    task.owner_id = owner.id if owner else None
    return task


@pytest.fixture
def session() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def service(session: AsyncMock, repo: AsyncMock) -> TaskService:
    return TaskService(session, repo)


async def test_create_assigns_owner_and_commits(service, session, repo) -> None:
    actor = _user()
    repo.create.return_value = _task(actor)

    await service.create(TaskCreate(title="Plan"), actor)

    repo.create.assert_awaited_once_with("Plan", TaskStatus.PENDING, owner_id=actor.id)
    session.commit.assert_awaited_once()


async def test_get_missing_raises_not_found(service, repo) -> None:
    repo.get.return_value = None

    with pytest.raises(NotFoundError):
        await service.get(uuid.uuid4(), _user())


async def test_get_other_users_task_is_not_found(service, repo) -> None:
    repo.get.return_value = _task(_user())

    with pytest.raises(NotFoundError):
        await service.get(uuid.uuid4(), _user())


async def test_owner_can_get_own_task(service, repo) -> None:
    actor = _user()
    task = _task(actor)
    repo.get.return_value = task

    assert await service.get(uuid.uuid4(), actor) is task


async def test_admin_can_get_any_task_including_unowned(service, repo) -> None:
    task = _task(None)
    repo.get.return_value = task

    assert await service.get(uuid.uuid4(), _user(UserRole.ADMIN)) is task


async def test_update_missing_rolls_back_without_commit(service, session, repo) -> None:
    repo.get.return_value = None

    with pytest.raises(NotFoundError):
        await service.update(uuid.uuid4(), TaskUpdate(status=TaskStatus.DONE), _user())

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


async def test_update_passes_only_supplied_fields(service, repo) -> None:
    actor = _user()
    task = _task(actor)
    repo.get.return_value = task

    await service.update(uuid.uuid4(), TaskUpdate(status=TaskStatus.DONE), actor)

    repo.update.assert_awaited_once_with(task, title=None, status=TaskStatus.DONE)


async def test_delete_removes_own_task(service, session, repo) -> None:
    actor = _user()
    task = _task(actor)
    repo.get.return_value = task

    await service.delete(uuid.uuid4(), actor)

    repo.delete.assert_awaited_once_with(task)
    session.commit.assert_awaited_once()


async def test_delete_other_users_task_is_refused(service, session, repo) -> None:
    repo.get.return_value = _task(_user())

    with pytest.raises(NotFoundError):
        await service.delete(uuid.uuid4(), _user())

    repo.delete.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.parametrize(
    ("role", "scoped"), [(UserRole.USER, True), (UserRole.ADMIN, False)]
)
async def test_list_scopes_by_role(service, repo, role, scoped) -> None:
    actor = _user(role)
    repo.list.return_value = [_task(actor)]
    repo.count.return_value = 7

    items, total = await service.list(
        actor,
        status=None,
        sort=TaskSortField.CREATED_AT,
        order=SortOrder.DESC,
        limit=1,
        offset=0,
    )

    expected_owner = actor.id if scoped else None
    assert repo.list.await_args.kwargs["owner_id"] == expected_owner
    assert repo.count.await_args.kwargs["owner_id"] == expected_owner
    assert (len(items), total) == (1, 7)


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
    service, session, repo, error, expected
) -> None:
    actor = _user()
    repo.create.return_value = _task(actor)
    session.commit.side_effect = error

    with pytest.raises(expected):
        await service.create(TaskCreate(title="Plan"), actor)

    session.rollback.assert_awaited_once()
