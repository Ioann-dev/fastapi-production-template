import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx2 as httpx
import jwt
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from tests.factories import PASSWORD, TEST_JWT_SECRET

AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"


async def _scalar(app: FastAPI, sql: str, **params: object):  # type: ignore[no-untyped-def]
    async with app.state.engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar()


async def _execute(app: FastAPI, sql: str, **params: object) -> None:
    async with app.state.engine.begin() as conn:
        await conn.execute(text(sql), params)


def _token(**overrides: object) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(uuid.uuid4()),
        "sid": str(uuid.uuid4()),
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    claims.update(overrides)
    return jwt.encode(claims, TEST_JWT_SECRET, algorithm="HS256")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- registration ---------------------------------------------------------


async def test_register_returns_public_user_only(anon: httpx.AsyncClient) -> None:
    response = await anon.post(
        f"{AUTH}/register", json={"email": "  Carol@Example.COM ", "password": PASSWORD}
    )

    body = response.json()
    assert response.status_code == 201
    assert body["email"] == "carol@example.com"
    assert body["role"] == "user"
    assert "password" not in body
    assert "password_hash" not in body
    assert PASSWORD not in response.text


async def test_password_is_stored_as_argon2id_hash(
    anon: httpx.AsyncClient, app: FastAPI
) -> None:
    await anon.post(
        f"{AUTH}/register", json={"email": "carol@example.com", "password": PASSWORD}
    )

    stored = await _scalar(app, "SELECT password_hash FROM users")

    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


async def test_duplicate_email_is_rejected_case_insensitively(
    anon: httpx.AsyncClient,
) -> None:
    await anon.post(
        f"{AUTH}/register", json={"email": "dave@example.com", "password": PASSWORD}
    )

    response = await anon.post(
        f"{AUTH}/register", json={"email": "DAVE@example.com", "password": PASSWORD}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "e@example.com", "password": "short"},
        {"email": "e@example.com", "password": "x" * 129},
        {"email": "e@example.com"},
        {"email": "e@example.com", "password": PASSWORD, "extra": 1},
    ],
)
async def test_register_rejects_invalid_payload(
    anon: httpx.AsyncClient, payload: dict
) -> None:
    response = await anon.post(f"{AUTH}/register", json=payload)

    assert response.status_code == 422
    assert PASSWORD not in response.text


async def test_register_cannot_choose_role(
    anon: httpx.AsyncClient, app: FastAPI
) -> None:
    for extra in ({"role": "admin"}, {"is_active": True}, {"id": str(uuid.uuid4())}):
        response = await anon.post(
            f"{AUTH}/register",
            json={"email": "mallory@example.com", "password": PASSWORD, **extra},
        )
        assert response.status_code == 422

    assert await _scalar(app, "SELECT count(*) FROM users") == 0


# --- login ----------------------------------------------------------------


async def test_login_returns_tokens(api: httpx.AsyncClient, anon: httpx.AsyncClient):
    response = await anon.post(
        f"{AUTH}/login", json={"email": "ALICE@example.com", "password": PASSWORD}
    )

    body = response.json()
    assert response.status_code == 200
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 15 * 60
    assert body["access_token"] and body["refresh_token"]


async def test_login_failures_are_indistinguishable(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    wrong_password = await anon.post(
        f"{AUTH}/login", json={"email": "alice@example.com", "password": "wrong"}
    )
    unknown_user = await anon.post(
        f"{AUTH}/login", json={"email": "ghost@example.com", "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()
    assert wrong_password.headers["www-authenticate"] == "Bearer"


async def test_inactive_user_cannot_log_in_or_use_existing_token(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, app: FastAPI
) -> None:
    assert (await api.get(ME)).status_code == 200
    await _execute(app, "UPDATE users SET is_active = false")

    login = await anon.post(
        f"{AUTH}/login", json={"email": "alice@example.com", "password": PASSWORD}
    )

    assert login.status_code == 401
    assert (await api.get(ME)).status_code == 401


# --- access tokens ---------------------------------------------------------


async def test_me_returns_current_user(api: httpx.AsyncClient) -> None:
    response = await api.get(ME)

    assert response.status_code == 200
    assert response.json()["email"] == "alice@example.com"


async def test_missing_or_malformed_authorization_is_401(
    anon: httpx.AsyncClient,
) -> None:
    for headers in ({}, {"Authorization": "Bearer"}, _bearer("garbage")):
        response = await anon.get(ME, headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        assert response.headers["www-authenticate"] == "Bearer"


def _live_claims(api: httpx.AsyncClient) -> dict:
    """Subject and session of a genuinely active login (read without verifying)."""
    token = api.headers["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, options={"verify_signature": False})
    return {"sub": claims["sub"], "sid": claims["sid"]}


async def test_forged_token_control_is_accepted(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    """Control: a correctly signed token for a live session works, so the
    rejection tests below fail for their stated reason and no other."""
    response = await anon.get(ME, headers=_bearer(_token(**_live_claims(api))))

    assert response.status_code == 200


async def test_expired_token_is_rejected(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    expired = _token(**_live_claims(api), exp=datetime.now(UTC) - timedelta(seconds=5))

    response = await anon.get(ME, headers=_bearer(expired))

    assert response.status_code == 401


async def test_token_with_wrong_signature_or_algorithm_is_rejected(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    claims = {
        **_live_claims(api),
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    forged = {
        "wrong secret": jwt.encode(claims, "x" * 40, algorithm="HS256"),
        "alg none": jwt.encode(claims, None, algorithm="none"),
        "other alg": jwt.encode(claims, TEST_JWT_SECRET, algorithm="HS384"),
    }
    for name, token in forged.items():
        response = await anon.get(ME, headers=_bearer(token))
        assert response.status_code == 401, name


async def test_token_missing_claims_or_wrong_type_is_rejected(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    live = _live_claims(api)
    now = datetime.now(UTC)
    no_exp = jwt.encode(
        {**live, "typ": "access", "iat": now}, TEST_JWT_SECRET, algorithm="HS256"
    )
    no_sid = jwt.encode(
        {
            "sub": live["sub"],
            "typ": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    for token in (
        no_exp,
        no_sid,
        _token(**live, typ="refresh"),
        _token(sub="not-a-uuid", sid=live["sid"]),
        _token(sub=live["sub"], sid="not-a-uuid"),
    ):
        assert (await anon.get(ME, headers=_bearer(token))).status_code == 401


async def test_token_for_deleted_user_is_rejected(anon: httpx.AsyncClient) -> None:
    response = await anon.get(ME, headers=_bearer(_token()))

    assert response.status_code == 401


async def test_refresh_token_is_not_accepted_as_access_token(
    anon: httpx.AsyncClient, api: httpx.AsyncClient
) -> None:
    tokens = (
        await anon.post(
            f"{AUTH}/login", json={"email": "alice@example.com", "password": PASSWORD}
        )
    ).json()

    response = await anon.get(ME, headers=_bearer(tokens["refresh_token"]))

    assert response.status_code == 401


# --- refresh rotation -------------------------------------------------------


async def _login(anon: httpx.AsyncClient) -> dict:
    return (
        await anon.post(
            f"{AUTH}/login", json={"email": "alice@example.com", "password": PASSWORD}
        )
    ).json()


async def test_refresh_rotates_tokens(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    first = await _login(anon)

    response = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": first["refresh_token"]}
    )

    second = response.json()
    assert response.status_code == 200
    assert second["refresh_token"] != first["refresh_token"]
    assert (
        await anon.get(ME, headers=_bearer(second["access_token"]))
    ).status_code == 200


async def test_only_hashes_of_refresh_tokens_are_stored(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, app: FastAPI
) -> None:
    tokens = await _login(anon)

    stored = await _scalar(
        app,
        "SELECT count(*) FROM refresh_tokens WHERE token_hash = :t",
        t=tokens["refresh_token"],
    )
    length = await _scalar(app, "SELECT max(length(token_hash)) FROM refresh_tokens")

    assert stored == 0
    assert length == 64


async def test_replaying_a_spent_token_revokes_the_whole_family(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    first = await _login(anon)
    second = (
        await anon.post(
            f"{AUTH}/refresh", json={"refresh_token": first["refresh_token"]}
        )
    ).json()

    replay = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": first["refresh_token"]}
    )
    descendant = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": second["refresh_token"]}
    )

    assert replay.status_code == 401
    assert descendant.status_code == 401  # revoked as a consequence of the replay


async def test_concurrent_replay_lets_exactly_one_request_win(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, new_client
) -> None:
    tokens = await _login(anon)
    clients = [new_client() for _ in range(6)]

    responses = await asyncio.gather(
        *(
            c.post(f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]})
            for c in clients
        )
    )

    codes = sorted(r.status_code for r in responses)
    assert codes == [200] + [401] * 5
    winner = next(r for r in responses if r.status_code == 200).json()
    # The replays are treated as theft, so the winner's new token is revoked too.
    again = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": winner["refresh_token"]}
    )
    assert again.status_code == 401


async def test_expired_and_unknown_refresh_tokens_are_rejected(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, app: FastAPI
) -> None:
    tokens = await _login(anon)
    await _execute(app, "UPDATE refresh_tokens SET expires_at = now() - interval '1 s'")

    expired = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    unknown = await anon.post(f"{AUTH}/refresh", json={"refresh_token": "nope"})

    assert expired.status_code == unknown.status_code == 401
    assert expired.json()["error"]["message"] == unknown.json()["error"]["message"]


# --- logout -----------------------------------------------------------------


async def test_logout_revokes_the_session(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    first = await _login(anon)
    second = (
        await anon.post(
            f"{AUTH}/refresh", json={"refresh_token": first["refresh_token"]}
        )
    ).json()

    logout = await anon.post(
        f"{AUTH}/logout", json={"refresh_token": second["refresh_token"]}
    )
    after = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": second["refresh_token"]}
    )

    assert logout.status_code == 204
    assert after.status_code == 401


async def test_logout_is_idempotent_and_does_not_reveal_validity(
    anon: httpx.AsyncClient,
) -> None:
    for token in ("unknown-token", "unknown-token"):
        response = await anon.post(f"{AUTH}/logout", json={"refresh_token": token})
        assert response.status_code == 204


async def test_logout_only_ends_one_session(
    api: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    laptop = await _login(anon)
    phone = await _login(anon)

    await anon.post(f"{AUTH}/logout", json={"refresh_token": laptop["refresh_token"]})
    still_valid = await anon.post(
        f"{AUTH}/refresh", json={"refresh_token": phone["refresh_token"]}
    )

    assert still_valid.status_code == 200
