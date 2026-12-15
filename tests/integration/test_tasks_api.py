import uuid

import httpx2 as httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.repositories.task import TaskRepository

BASE = "/api/v1/tasks"


async def _create(api: httpx.AsyncClient, title: str, **extra: str) -> dict:
    response = await api.post(BASE, json={"title": title, **extra})
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_returns_201_with_location(api: httpx.AsyncClient) -> None:
    response = await api.post(BASE, json={"title": "  Draft proposal "})

    body = response.json()
    assert response.status_code == 201
    assert body["title"] == "Draft proposal"
    assert body["status"] == "pending"
    assert response.headers["location"].endswith(f"{BASE}/{body['id']}")


async def test_get_returns_task(api: httpx.AsyncClient) -> None:
    created = await _create(api, "Read RFC")

    response = await api.get(f"{BASE}/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


async def test_missing_task_returns_404_envelope(api: httpx.AsyncClient) -> None:
    missing = uuid.uuid4()

    for call in (
        api.get(f"{BASE}/{missing}"),
        api.patch(f"{BASE}/{missing}", json={"status": "done"}),
        api.delete(f"{BASE}/{missing}"),
    ):
        response = await call
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


async def test_invalid_uuid_returns_422(api: httpx.AsyncClient) -> None:
    response = await api.get(f"{BASE}/not-a-uuid")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": ""},
        {"title": "   "},
        {"title": "x" * 201},
        {"title": "ok", "status": "archived"},
        {"title": "ok", "unknown": 1},
        {"title": 123},
    ],
)
async def test_create_rejects_invalid_payload(
    api: httpx.AsyncClient, payload: dict
) -> None:
    response = await api.post(BASE, json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_patch_updates_fields_and_timestamp(api: httpx.AsyncClient) -> None:
    created = await _create(api, "Refactor")

    response = await api.patch(f"{BASE}/{created['id']}", json={"status": "done"})

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "done"
    assert body["title"] == "Refactor"
    assert body["updated_at"] > created["updated_at"]
    assert body["created_at"] == created["created_at"]


@pytest.mark.parametrize("payload", [{}, {"title": None}, {"status": "nope"}])
async def test_patch_rejects_invalid_payload(
    api: httpx.AsyncClient, payload: dict
) -> None:
    created = await _create(api, "Refactor")

    response = await api.patch(f"{BASE}/{created['id']}", json=payload)

    assert response.status_code == 422


async def test_delete_returns_204_then_404(api: httpx.AsyncClient) -> None:
    created = await _create(api, "Temporary")

    first = await api.delete(f"{BASE}/{created['id']}")
    second = await api.get(f"{BASE}/{created['id']}")

    assert first.status_code == 204
    assert first.content == b""
    assert second.status_code == 404


async def test_list_filters_by_status(api: httpx.AsyncClient) -> None:
    await _create(api, "A")
    await _create(api, "B", status="done")
    await _create(api, "C", status="done")

    body = (await api.get(BASE, params={"status": "done"})).json()

    assert body["total"] == 2
    assert {t["title"] for t in body["items"]} == {"B", "C"}


async def test_list_sorting(api: httpx.AsyncClient) -> None:
    for title in ("banana", "cherry", "apple"):
        await _create(api, title)

    asc = (await api.get(BASE, params={"sort": "title", "order": "asc"})).json()
    desc = (await api.get(BASE, params={"sort": "title", "order": "desc"})).json()

    assert [t["title"] for t in asc["items"]] == ["apple", "banana", "cherry"]
    assert [t["title"] for t in desc["items"]] == ["cherry", "banana", "apple"]


async def test_default_sort_is_newest_first(api: httpx.AsyncClient) -> None:
    await _create(api, "first")
    await _create(api, "second")

    items = (await api.get(BASE)).json()["items"]

    assert [t["title"] for t in items] == ["second", "first"]


async def test_pagination_is_stable_with_equal_sort_keys(
    api: httpx.AsyncClient,
) -> None:
    # Equal status values force the id tie-breaker to decide the order.
    for i in range(5):
        await _create(api, f"task {i}")

    params = {"sort": "status", "order": "asc", "limit": 2}
    pages = [
        (await api.get(BASE, params={**params, "offset": o})).json() for o in (0, 2, 4)
    ]
    ids = [t["id"] for p in pages for t in p["items"]]

    assert [len(p["items"]) for p in pages] == [2, 2, 1]
    assert pages[0]["total"] == 5
    assert len(set(ids)) == 5
    assert ids == sorted(ids)  # ties are ordered by id


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"sort": "id; DROP TABLE tasks"},
        {"sort": "password"},
        {"order": "sideways"},
        {"status": "archived"},
    ],
)
async def test_list_rejects_invalid_query(api: httpx.AsyncClient, params: dict) -> None:
    response = await api.get(BASE, params=params)

    assert response.status_code == 422


async def test_failed_commit_rolls_back_and_returns_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_commit(self) -> None:
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    with monkeypatch.context() as m:
        m.setattr("sqlalchemy.ext.asyncio.AsyncSession.commit", failing_commit)
        response = await api.post(BASE, json={"title": "Never persisted"})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert (await api.get(BASE)).json()["total"] == 0


async def test_constraint_violation_returns_409_and_persists_nothing(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = TaskRepository.create

    async def bypass_validation(self, title, *args, **kwargs):  # type: ignore[no-untyped-def]
        return await original(self, "   ", *args, **kwargs)  # blank-title CHECK

    with monkeypatch.context() as m:
        m.setattr(TaskRepository, "create", bypass_validation)
        response = await api.post(BASE, json={"title": "valid"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert (await api.get(BASE)).json()["total"] == 0


async def test_database_down_returns_503_without_leaking(
    test_database_url: str,
) -> None:
    from sqlalchemy.engine import make_url

    from app.core.security import create_access_token
    from app.main import create_app
    from tests.factories import make_settings

    dead = make_url(test_database_url).set(port=1, password="placeholder-secret")
    settings = make_settings(
        database_url=dead.render_as_string(hide_password=False), db_connect_timeout=1
    )
    token, _ = create_access_token(str(uuid.uuid4()), str(uuid.uuid4()), settings)
    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(BASE, headers={"Authorization": f"Bearer {token}"})
    await app.state.engine.dispose()

    assert response.status_code == 503
    assert "placeholder-secret" not in response.text


async def test_openapi_documents_endpoints_and_errors(api: httpx.AsyncClient) -> None:
    spec = (await api.get("/openapi.json")).json()

    assert set(spec["paths"]) >= {f"{BASE}", f"{BASE}/{{task_id}}"}
    get_op = spec["paths"][f"{BASE}/{{task_id}}"]["get"]
    assert {"401", "404", "422", "503"} <= set(get_op["responses"])
    assert "examples" in spec["components"]["schemas"]["TaskRead"]
