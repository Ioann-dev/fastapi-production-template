import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from app.api.deps import CurrentUser, TaskServiceDep
from app.models import TaskStatus
from app.schemas.errors import ErrorResponse
from app.schemas.task import (
    SortOrder,
    TaskCreate,
    TaskPage,
    TaskRead,
    TaskSortField,
    TaskUpdate,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])

_validation = {
    422: {"model": ErrorResponse, "description": "Request validation failed."}
}
_not_found = {
    404: {
        "model": ErrorResponse,
        "description": "Task not found (or owned by another user).",
    }
}
_unauthorized = {
    401: {"model": ErrorResponse, "description": "Missing or invalid access token."}
}
_unavailable = {503: {"model": ErrorResponse, "description": "Database unavailable."}}
_conflict = {409: {"model": ErrorResponse, "description": "Data constraint violated."}}


@router.post(
    "",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task",
    responses={**_unauthorized, **_validation, **_conflict, **_unavailable},
)
async def create_task(
    payload: TaskCreate,
    service: TaskServiceDep,
    user: CurrentUser,
    request: Request,
    response: Response,
) -> TaskRead:
    """Create a task owned by the caller; `Location` points at the new resource."""
    task = await service.create(payload, user)
    response.headers["Location"] = str(request.url_for("get_task", task_id=task.id))
    return TaskRead.model_validate(task)


@router.get(
    "",
    response_model=TaskPage,
    summary="List tasks",
    responses={**_unauthorized, **_validation, **_unavailable},
)
async def list_tasks(
    service: TaskServiceDep,
    user: CurrentUser,
    status: Annotated[
        TaskStatus | None, Query(description="Only return tasks with this status.")
    ] = None,
    sort: Annotated[
        TaskSortField, Query(description="Field to sort by.")
    ] = TaskSortField.CREATED_AT,
    order: Annotated[SortOrder, Query(description="Sort direction.")] = SortOrder.DESC,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size.")] = 20,
    offset: Annotated[int, Query(ge=0, description="Items to skip.")] = 0,
) -> TaskPage:
    """List the caller's tasks (all tasks for administrators), with filtering,
    sorting and offset pagination.

    Ordering is deterministic: ties on the sort field are broken by task id, so
    pages never overlap or skip items while the data is unchanged.
    """
    items, total = await service.list(
        user, status=status, sort=sort, order=order, limit=limit, offset=offset
    )
    return TaskPage(
        items=[TaskRead.model_validate(t) for t in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{task_id}",
    response_model=TaskRead,
    summary="Get a task",
    responses={**_unauthorized, **_validation, **_not_found, **_unavailable},
)
async def get_task(
    task_id: uuid.UUID, service: TaskServiceDep, user: CurrentUser
) -> TaskRead:
    return TaskRead.model_validate(await service.get(task_id, user))


@router.patch(
    "/{task_id}",
    response_model=TaskRead,
    summary="Update a task",
    responses={
        **_unauthorized,
        **_validation,
        **_not_found,
        **_conflict,
        **_unavailable,
    },
)
async def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    service: TaskServiceDep,
    user: CurrentUser,
) -> TaskRead:
    """Partially update a task. At least one of `title` or `status` is required."""
    return TaskRead.model_validate(await service.update(task_id, payload, user))


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a task",
    responses={**_unauthorized, **_validation, **_not_found, **_unavailable},
)
async def delete_task(
    task_id: uuid.UUID, service: TaskServiceDep, user: CurrentUser
) -> Response:
    await service.delete(task_id, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
