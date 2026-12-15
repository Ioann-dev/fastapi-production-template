import pytest
from pydantic import ValidationError

from app.models import TaskStatus
from app.schemas.task import TaskCreate, TaskUpdate


def test_create_trims_title_and_defaults_status() -> None:
    task = TaskCreate(title="  Plan sprint  ")

    assert task.title == "Plan sprint"
    assert task.status is TaskStatus.PENDING


@pytest.mark.parametrize("title", ["", "   ", "x" * 201])
def test_create_rejects_invalid_titles(title: str) -> None:
    with pytest.raises(ValidationError):
        TaskCreate(title=title)


def test_create_rejects_unknown_status_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        TaskCreate(title="ok", status="archived")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TaskCreate(title="ok", owner="nobody")  # type: ignore[call-arg]


def test_update_requires_at_least_one_field() -> None:
    with pytest.raises(ValidationError):
        TaskUpdate()


def test_update_rejects_explicit_null() -> None:
    with pytest.raises(ValidationError):
        TaskUpdate(title=None)


def test_update_accepts_partial_payload() -> None:
    update = TaskUpdate(status=TaskStatus.DONE)

    assert update.title is None
    assert update.status is TaskStatus.DONE
