from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import AdminUser, CurrentUser, SessionDep
from app.repositories.user import UserRepository
from app.schemas.auth import UserRead
from app.schemas.errors import ErrorResponse
from app.services.transaction import unit_of_work

router = APIRouter(prefix="/users", tags=["users"])

_auth_errors = {
    401: {"model": ErrorResponse, "description": "Missing or invalid access token."},
    403: {"model": ErrorResponse, "description": "Administrator role required."},
}


@router.get(
    "/me",
    response_model=UserRead,
    summary="Current user",
    responses={401: _auth_errors[401]},
)
async def read_me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


def _repo(session: SessionDep) -> UserRepository:
    return UserRepository(session)


@router.get(
    "",
    response_model=list[UserRead],
    summary="List users (admin only)",
    responses=_auth_errors,
)
async def list_users(
    _: AdminUser,
    session: SessionDep,
    repo: Annotated[UserRepository, Depends(_repo)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[UserRead]:
    async with unit_of_work(session, write=False):
        users = await repo.list(limit=limit, offset=offset)
    return [UserRead.model_validate(u) for u in users]
