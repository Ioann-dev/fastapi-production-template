from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import PasswordManager
from app.db.session import get_session
from app.models import User, UserRole
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.task import TaskRepository
from app.repositories.user import UserRepository
from app.services.auth import AuthService
from app.services.task import TaskService

# auto_error=False so a missing header yields our error envelope, not FastAPI's.
_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_auth_service(session: SessionDep, request: Request) -> AuthService:
    state = request.app.state
    settings: Settings = state.settings
    passwords: PasswordManager = state.password_manager
    return AuthService(
        session,
        UserRepository(session),
        RefreshTokenRepository(session),
        passwords,
        settings,
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    auth: AuthServiceDep,
) -> User:
    if credentials is None:
        raise UnauthorizedError("Authentication required.")
    return await auth.authenticate(credentials.credentials)


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role is not UserRole.ADMIN:
        raise ForbiddenError("Administrator role required.")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


def get_task_service(session: SessionDep) -> TaskService:
    return TaskService(session, TaskRepository(session))


TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]
