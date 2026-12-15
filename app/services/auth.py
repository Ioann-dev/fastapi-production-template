"""Registration, login, token refresh/rotation and logout."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, UnauthorizedError
from app.core.security import (
    PasswordManager,
    create_access_token,
    decode_access_token,
    hash_refresh_token,
    new_refresh_token,
)
from app.models import User, UserRole
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.user import UserRepository
from app.schemas.auth import TokenPair
from app.services.transaction import unit_of_work

logger = logging.getLogger(__name__)

# One message for every credential failure, so responses reveal nothing about
# whether an email exists or which check failed.
_BAD_CREDENTIALS = "Invalid email or password."
_BAD_REFRESH = "Invalid or expired refresh token."


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        users: UserRepository,
        tokens: RefreshTokenRepository,
        passwords: PasswordManager,
        settings: Settings,
    ) -> None:
        self._session = session
        self._users = users
        self._tokens = tokens
        self._passwords = passwords
        self._settings = settings

    async def register(self, email: str, password: str) -> User:
        """Public registration: the role is fixed to USER and cannot be passed in."""
        return await self.create_user(email, password, UserRole.USER)

    async def create_user(self, email: str, password: str, role: UserRole) -> User:
        """Internal entry point (also used by the admin CLI), not exposed via API."""
        password_hash = await self._passwords.hash(password)
        async with unit_of_work(self._session, write=True):
            try:
                return await self._users.create(
                    email=email, password_hash=password_hash, role=role
                )
            except IntegrityError as exc:
                raise ConflictError("Email is already registered.") from exc

    async def login(self, email: str, password: str) -> TokenPair:
        user = await self._load_user_by_email(email)
        # Always verify (a dummy hash for unknown emails) so timing is similar.
        valid = await self._passwords.verify(
            user.password_hash if user else None, password
        )
        locked = (
            user is not None
            and user.locked_until is not None
            and user.locked_until > datetime.now(UTC)
        )
        if user is None or not valid or not user.is_active or locked:
            # A locked account looks exactly like a wrong password, so the
            # response never reveals that the account exists or is locked.
            if user is not None and not valid and not locked:
                await self._record_failed_login(user.id)
            raise UnauthorizedError(_BAD_CREDENTIALS)
        async with unit_of_work(self._session, write=True):
            await self._users.reset_failed_logins(user.id)
            if self._passwords.needs_rehash(user.password_hash):
                await self._users.set_password_hash(
                    user, await self._passwords.hash(password)
                )
            return await self._issue(user.id, family_id=uuid.uuid4())

    async def refresh(self, raw_token: str) -> TokenPair:
        """Rotate: the presented token is spent and a new pair is issued."""
        token_hash = hash_refresh_token(raw_token)
        pair: TokenPair | None = None
        async with unit_of_work(self._session, write=True):
            spent = await self._tokens.consume(token_hash)
            if spent is None:
                await self._handle_unusable(token_hash)
            else:
                user = await self._users.get(spent.user_id)
                if user is None or not user.is_active:
                    await self._tokens.revoke_family(spent.family_id)
                else:
                    pair = await self._issue(user.id, family_id=spent.family_id)
        # Raised after the block so that revocations above are committed.
        if pair is None:
            raise UnauthorizedError(_BAD_REFRESH)
        return pair

    async def logout(self, raw_token: str) -> None:
        """Revoke the token's whole family. Idempotent: unknown tokens are ignored."""
        async with unit_of_work(self._session, write=True):
            stored = await self._tokens.get_by_hash(hash_refresh_token(raw_token))
            if stored is not None:
                await self._tokens.revoke_family(stored.family_id)

    async def authenticate(self, access_token: str) -> User:
        """Resolve a bearer token to an active user (role comes from the database).

        Besides the signature and expiry, the token's login session must still
        be active. This is what makes logout, reuse detection and deactivation
        revoke access tokens immediately, at the cost of one indexed query.
        """
        claims = decode_access_token(access_token, self._settings)
        try:
            user_id = uuid.UUID(claims.user_id)
            session_id = uuid.UUID(claims.session_id)
        except ValueError as exc:
            raise UnauthorizedError("Invalid or expired token.") from exc
        async with unit_of_work(self._session, write=False):
            user = await self._users.get(user_id)
            session_active = user is not None and await self._tokens.has_active_session(
                session_id
            )
        if user is None or not user.is_active or not session_active:
            raise UnauthorizedError("Invalid or expired token.")
        return user

    async def _record_failed_login(self, user_id: uuid.UUID) -> None:
        # Committed on its own: the failure must persist although the request
        # then ends with an error.
        async with unit_of_work(self._session, write=True):
            await self._users.record_failed_login(
                user_id,
                max_failures=self._settings.login_max_failures,
                lockout=timedelta(minutes=self._settings.login_lockout_minutes),
            )
        logger.info(
            "login_failed", extra={"event": "login_failed", "user_id": str(user_id)}
        )

    async def _load_user_by_email(self, email: str) -> User | None:
        async with unit_of_work(self._session, write=False):
            return await self._users.get_by_email(email)

    async def _handle_unusable(self, token_hash: str) -> None:
        """A token that cannot be consumed is unknown, expired or already spent.

        Presenting an already-spent token means it was replayed (or stolen), so
        every token in its family is revoked.
        """
        stored = await self._tokens.get_by_hash(token_hash)
        if stored is not None and stored.revoked_at is not None:
            logger.warning(
                "Refresh token reuse detected; revoking session",
                extra={"event": "refresh_reuse", "user_id": str(stored.user_id)},
            )
            await self._tokens.revoke_family(stored.family_id)

    async def _issue(self, user_id: uuid.UUID, *, family_id: uuid.UUID) -> TokenPair:
        raw = new_refresh_token()
        expires_at = datetime.now(UTC) + timedelta(
            days=self._settings.refresh_token_ttl_days
        )
        await self._tokens.add(
            user_id=user_id,
            family_id=family_id,
            token_hash=hash_refresh_token(raw),
            expires_at=expires_at,
        )
        access, expires_in = create_access_token(
            str(user_id), str(family_id), self._settings
        )
        return TokenPair(access_token=access, refresh_token=raw, expires_in=expires_in)
