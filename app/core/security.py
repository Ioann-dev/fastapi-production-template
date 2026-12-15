"""Password hashing and JWT access tokens."""

import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.core.errors import UnauthorizedError

JWT_ALGORITHM = "HS256"  # fixed, never read from the token header
_ACCESS_TYPE = "access"


class PasswordManager:
    """Argon2id hashing. CPU-bound work runs in a thread to keep the loop free."""

    def __init__(self, settings: Settings) -> None:
        self._hasher = PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost_kib,
            parallelism=settings.argon2_parallelism,
        )
        # Verified when the account does not exist, so unknown and known
        # emails take comparable time.
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(16))

    async def hash(self, password: str) -> str:
        return await asyncio.to_thread(self._hasher.hash, password)

    async def verify(self, password_hash: str | None, password: str) -> bool:
        try:
            await asyncio.to_thread(
                self._hasher.verify, password_hash or self._dummy_hash, password
            )
        except (VerificationError, InvalidHashError):
            return False
        return password_hash is not None

    def needs_rehash(self, password_hash: str) -> bool:
        return self._hasher.check_needs_rehash(password_hash)


class AccessClaims(NamedTuple):
    user_id: str
    session_id: str


def create_access_token(
    user_id: str, session_id: str, settings: Settings
) -> tuple[str, int]:
    """Return (signed JWT, lifetime in seconds).

    `sid` ties the token to a login session (the refresh-token family), so
    revoking the session invalidates its access tokens immediately.
    """
    now = datetime.now(UTC)
    ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    claims = {
        "sub": user_id,
        "sid": session_id,
        "typ": _ACCESS_TYPE,
        "iat": now,
        "exp": now + ttl,
    }
    token = jwt.encode(
        claims, settings.jwt_secret.get_secret_value(), algorithm=JWT_ALGORITHM
    )
    return token, int(ttl.total_seconds())


def decode_access_token(token: str, settings: Settings) -> AccessClaims:
    """Validate signature, algorithm, expiry and type; return subject and session."""
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[JWT_ALGORITHM],  # explicit allowlist rejects "none"/RS256
            options={"require": ["exp", "iat", "sub", "sid", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid or expired token.") from exc
    if claims["typ"] != _ACCESS_TYPE:
        raise UnauthorizedError("Invalid or expired token.")
    return AccessClaims(str(claims["sub"]), str(claims["sid"]))


def new_refresh_token() -> str:
    """Opaque, high-entropy token returned to the client exactly once."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    # SHA-256 is sufficient: the input has 384 bits of entropy, so there is
    # nothing to brute-force and no need for a slow password hash.
    return hashlib.sha256(token.encode()).hexdigest()
