import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import Settings
from app.core.errors import UnauthorizedError
from app.core.security import (
    PasswordManager,
    create_access_token,
    decode_access_token,
    hash_refresh_token,
    new_refresh_token,
)
from tests.factories import TEST_JWT_SECRET, make_settings


@pytest.fixture
def settings() -> Settings:
    return make_settings()


async def test_password_hash_is_argon2id_and_verifies(settings: Settings) -> None:
    manager = PasswordManager(settings)

    hashed = await manager.hash("correct horse battery staple")

    assert hashed.startswith("$argon2id$")
    assert await manager.verify(hashed, "correct horse battery staple")
    assert not await manager.verify(hashed, "wrong password!!")


async def test_hashes_are_salted(settings: Settings) -> None:
    manager = PasswordManager(settings)

    assert await manager.hash("same password 123") != await manager.hash(
        "same password 123"
    )


async def test_verify_without_hash_always_fails(settings: Settings) -> None:
    assert not await PasswordManager(settings).verify(None, "anything at all")


async def test_malformed_hash_fails_closed(settings: Settings) -> None:
    assert not await PasswordManager(settings).verify("not-a-hash", "password")


def test_access_token_round_trip(settings: Settings) -> None:
    user_id, session_id = str(uuid.uuid4()), str(uuid.uuid4())

    token, expires_in = create_access_token(user_id, session_id, settings)

    claims = decode_access_token(token, settings)
    assert (claims.user_id, claims.session_id) == (user_id, session_id)
    assert expires_in == settings.access_token_ttl_minutes * 60


def _encode(settings: Settings, *, key: str | None, alg: str, **claims: object) -> str:
    now = datetime.now(UTC)
    base = {
        "sub": "u",
        "sid": "s",
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(minutes=1),
    }
    base.update(claims)
    return jwt.encode(base, key, algorithm=alg)


@pytest.mark.parametrize(
    "build",
    [
        lambda s: _encode(
            s, key=TEST_JWT_SECRET, alg="HS256", exp=datetime(2000, 1, 1, tzinfo=UTC)
        ),
        lambda s: _encode(s, key="y" * 40, alg="HS256"),
        lambda s: _encode(s, key=None, alg="none"),
        lambda s: _encode(s, key=TEST_JWT_SECRET, alg="HS384"),
        lambda s: _encode(s, key=TEST_JWT_SECRET, alg="HS256", typ="refresh"),
        lambda s: "not.a.jwt",
    ],
    ids=[
        "expired",
        "bad-signature",
        "alg-none",
        "alg-confusion",
        "wrong-type",
        "garbage",
    ],
)
def test_invalid_tokens_are_rejected(settings: Settings, build) -> None:
    with pytest.raises(UnauthorizedError):
        decode_access_token(build(settings), settings)


def test_refresh_tokens_are_random_and_hash_is_stable() -> None:
    first, second = new_refresh_token(), new_refresh_token()

    assert first != second
    assert len(first) >= 64
    assert hash_refresh_token(first) == hash_refresh_token(first)
    assert hash_refresh_token(first) != first
    assert len(hash_refresh_token(first)) == 64
