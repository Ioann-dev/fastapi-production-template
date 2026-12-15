import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.models import TaskStatus

# Whitespace is trimmed before the length check, so "   " is rejected as blank.
TaskTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    Field(
        description="Short task title (1-200 characters, surrounding spaces trimmed)."
    ),
]


class TaskCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [{"title": "Write the release notes", "status": "pending"}]
        },
    )

    title: TaskTitle
    status: TaskStatus = TaskStatus.PENDING


class TaskUpdate(BaseModel):
    """Partial update: only the supplied fields change."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"status": "done"}]},
    )

    title: TaskTitle | None = None
    status: TaskStatus | None = None

    @model_validator(mode="after")
    def _require_meaningful_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Fields must not be null.")
        return self


class TaskRead(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "7b1f4c3e-5a2d-4e8b-9c61-2f0d8a3b9e14",
                    "title": "Write the release notes",
                    "status": "pending",
                    "owner_id": "3c9d1a52-8e47-4f0b-a6d2-91b5c7e0f348",
                    "created_at": "2026-01-15T09:30:00Z",
                    "updated_at": "2026-01-15T09:30:00Z",
                }
            ]
        },
    )

    id: uuid.UUID
    title: str
    status: TaskStatus
    owner_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class TaskPage(BaseModel):
    items: list[TaskRead]
    total: int = Field(description="Number of tasks matching the filter.", ge=0)
    limit: int
    offset: int


class TaskSortField(StrEnum):
    """Allowlisted sort columns; anything else is rejected with 422."""

    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
    TITLE = "title"
    STATUS = "status"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"
