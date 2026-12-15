from fastapi import APIRouter, Response, status

from app.api.deps import AuthServiceDep
from app.core.rate_limit import rate_limit
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
    UserRead,
)
from app.schemas.errors import ErrorResponse

router = APIRouter(prefix="/auth", tags=["auth"])

_invalid = {422: {"model": ErrorResponse, "description": "Request validation failed."}}
_unauthorized = {
    401: {"model": ErrorResponse, "description": "Invalid credentials or token."}
}
_unavailable = {503: {"model": ErrorResponse, "description": "Database unavailable."}}
_limited = {
    429: {
        "model": ErrorResponse,
        "description": "Rate limit exceeded; see the Retry-After header.",
    }
}


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a user",
    dependencies=[rate_limit("register")],
    responses={
        409: {"model": ErrorResponse, "description": "Email already registered."},
        **_invalid,
        **_limited,
        **_unavailable,
    },
)
async def register(payload: RegisterRequest, auth: AuthServiceDep) -> UserRead:
    """Create an account. New accounts always receive the `user` role."""
    user = await auth.register(payload.email, payload.password)
    return UserRead.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPair,
    summary="Log in",
    dependencies=[rate_limit("login")],
    responses={**_unauthorized, **_invalid, **_limited, **_unavailable},
)
async def login(payload: LoginRequest, auth: AuthServiceDep) -> TokenPair:
    """Exchange credentials for a short-lived access token and a refresh token."""
    return await auth.login(payload.email, payload.password)


@router.post(
    "/refresh",
    response_model=TokenPair,
    summary="Rotate a refresh token",
    dependencies=[rate_limit("refresh")],
    responses={**_unauthorized, **_invalid, **_limited, **_unavailable},
)
async def refresh(payload: RefreshRequest, auth: AuthServiceDep) -> TokenPair:
    """Spend a refresh token and receive a new access/refresh pair.

    Each refresh token is single-use. Presenting a spent token revokes every
    token issued from the same login.
    """
    return await auth.refresh(payload.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Log out",
    responses={**_invalid, **_unavailable},
)
async def logout(payload: RefreshRequest, auth: AuthServiceDep) -> Response:
    """Revoke the session behind a refresh token. Always returns 204."""
    await auth.logout(payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
