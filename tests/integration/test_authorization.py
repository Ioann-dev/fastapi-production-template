import uuid

import httpx2 as httpx
from fastapi import FastAPI
from sqlalchemy import text

from app.cli import assign_legacy_tasks
from tests.factories import PASSWORD

TASKS = "/api/v1/tasks"


async def _create(client: httpx.AsyncClient, title: str) -> dict:
    response = await client.post(TASKS, json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


async def test_every_task_endpoint_requires_authentication(
    anon: httpx.AsyncClient,
) -> None:
    some_id = uuid.uuid4()
    calls = [
        anon.post(TASKS, json={"title": "x"}),
        anon.get(TASKS),
        anon.get(f"{TASKS}/{some_id}"),
        anon.patch(f"{TASKS}/{some_id}", json={"status": "done"}),
        anon.delete(f"{TASKS}/{some_id}"),
    ]
    for call in calls:
        response = await call
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"


async def test_created_task_belongs_to_the_caller(api: httpx.AsyncClient) -> None:
    me = (await api.get("/api/v1/users/me")).json()

    task = await _create(api, "Mine")

    assert task["owner_id"] == me["id"]


async def test_owner_cannot_be_set_through_the_api(
    api: httpx.AsyncClient, bob: httpx.AsyncClient
) -> None:
    bob_id = (await bob.get("/api/v1/users/me")).json()["id"]
    task = await _create(api, "Mine")

    created = await api.post(TASKS, json={"title": "x", "owner_id": bob_id})
    patched = await api.patch(f"{TASKS}/{task['id']}", json={"owner_id": bob_id})

    assert created.status_code == 422
    assert patched.status_code == 422
    assert (await api.get(f"{TASKS}/{task['id']}")).json()["owner_id"] != bob_id


async def test_users_cannot_access_each_others_tasks(
    api: httpx.AsyncClient, bob: httpx.AsyncClient
) -> None:
    task = await _create(api, "Alice only")
    url = f"{TASKS}/{task['id']}"

    responses = [
        await bob.get(url),
        await bob.patch(url, json={"title": "hijacked"}),
        await bob.delete(url),
    ]

    for response in responses:
        # 404 rather than 403: the existence of other users' tasks is not revealed.
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
    intact = (await api.get(url)).json()
    assert intact["title"] == "Alice only"


async def test_list_is_scoped_to_the_caller(
    api: httpx.AsyncClient, bob: httpx.AsyncClient
) -> None:
    await _create(api, "alice-1")
    await _create(api, "alice-2")
    await _create(bob, "bob-1")

    alice_view = (await api.get(TASKS)).json()
    bob_view = (await bob.get(TASKS)).json()

    assert alice_view["total"] == 2
    assert {t["title"] for t in bob_view["items"]} == {"bob-1"}
    assert bob_view["total"] == 1


async def test_admin_can_access_all_tasks(
    api: httpx.AsyncClient, bob: httpx.AsyncClient, admin: httpx.AsyncClient
) -> None:
    alice_task = await _create(api, "alice-1")
    await _create(bob, "bob-1")

    listing = (await admin.get(TASKS)).json()
    fetched = await admin.get(f"{TASKS}/{alice_task['id']}")
    updated = await admin.patch(f"{TASKS}/{alice_task['id']}", json={"status": "done"})
    deleted = await admin.delete(f"{TASKS}/{alice_task['id']}")

    assert listing["total"] == 2
    assert fetched.status_code == 200
    assert updated.json()["owner_id"] == alice_task["owner_id"]  # owner unchanged
    assert deleted.status_code == 204


async def test_admin_endpoints_enforce_roles(
    api: httpx.AsyncClient, admin: httpx.AsyncClient, anon: httpx.AsyncClient
) -> None:
    as_admin = await admin.get("/api/v1/users")
    as_user = await api.get("/api/v1/users")
    as_anon = await anon.get("/api/v1/users")

    assert as_admin.status_code == 200
    assert {u["email"] for u in as_admin.json()} == {
        "alice@example.com",
        "root@example.com",
    }
    assert all("password_hash" not in u for u in as_admin.json())
    assert as_user.status_code == 403
    assert as_user.json()["error"]["code"] == "forbidden"
    assert as_anon.status_code == 401


async def test_public_registration_never_yields_an_admin(
    api: httpx.AsyncClient, anon: httpx.AsyncClient, app: FastAPI
) -> None:
    await anon.post(
        "/api/v1/auth/register", json={"email": "eve@example.com", "password": PASSWORD}
    )

    async with app.state.engine.connect() as conn:
        admins = (
            await conn.execute(text("SELECT count(*) FROM users WHERE role = 'admin'"))
        ).scalar()

    assert admins == 0


async def test_legacy_tasks_are_admin_only_until_assigned(
    api: httpx.AsyncClient, admin: httpx.AsyncClient, app: FastAPI
) -> None:
    legacy_id = uuid.uuid4()
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO tasks (id, title) VALUES (:id, 'Pre-existing task')"),
            {"id": legacy_id},
        )

    user_sees = await api.get(f"{TASKS}/{legacy_id}")
    admin_sees = await admin.get(f"{TASKS}/{legacy_id}")
    assigned = await assign_legacy_tasks(app.state.settings, "alice@example.com")
    owner_sees = await api.get(f"{TASKS}/{legacy_id}")

    assert user_sees.status_code == 404
    assert admin_sees.status_code == 200
    assert admin_sees.json()["owner_id"] is None
    assert assigned == 1
    assert owner_sees.status_code == 200
