# fastapi-production-template

A compact FastAPI service skeleton: app factory, environment-based settings, a structured error envelope, an async PostgreSQL layer with migrations, a versioned Task REST API with a service layer, and tests. It is an engineering reference, not a full platform.

**Stack:** Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2.0 (async) with asyncpg, Alembic, uv, Pydantic Settings, Ruff, Pytest.

## Quick start

```bash
uv sync                                  # install dependencies from uv.lock
cp .env.example .env                     # local configuration (placeholder credentials)
docker compose up -d db                  # PostgreSQL 16 on localhost:5433
uv run alembic upgrade head              # apply migrations
uv run uvicorn app.main:app --reload     # http://127.0.0.1:8000/docs
```

```bash
curl http://127.0.0.1:8000/health        # liveness: process is up
curl http://127.0.0.1:8000/health/ready  # readiness: database is reachable
```

The application starts without a database; only `/health/ready` (and future
database-backed routes) depend on it.

## Development

```bash
uv run ruff check .       # lint
uv run ruff format .      # format
uv run pytest                      # all tests
uv run pytest -m "not integration" # unit tests only (no database needed)
```

## Layout

```
app/
  main.py            # create_app() factory
  api/
    router.py        # aggregates route modules
    deps.py          # dependency wiring (session -> repository -> service)
    routes/health.py # GET /health, GET /health/ready
    routes/tasks.py  # /api/v1/tasks
  core/
    config.py        # Settings (APP_* env vars / .env)
    errors.py        # AppError hierarchy + exception handlers
  schemas/           # Pydantic request/response models
  services/task.py   # business rules and transaction handling
  db/
    base.py          # DeclarativeBase + constraint naming convention
    session.py       # engine, session factory, get_session dependency
  models/task.py     # Task entity
  repositories/task.py
alembic/             # migration environment and versions
docker-compose.yml   # local PostgreSQL 16
tests/
  unit/              # no external services
  integration/       # real PostgreSQL (repository, migrations, readiness)
```

## API

Interactive documentation: `/docs` (Swagger UI), `/redoc`, `/openapi.json`.

| Method | Path                  | Success | Description                                  |
| ------ | --------------------- | ------- | -------------------------------------------- |
| POST   | `/api/v1/tasks`       | 201     | Create a task (`Location` header is set)     |
| GET    | `/api/v1/tasks`       | 200     | List with filter, sort and pagination        |
| GET    | `/api/v1/tasks/{id}`  | 200     | Retrieve one task                            |
| PATCH  | `/api/v1/tasks/{id}`  | 200     | Partial update of `title` and/or `status`    |
| DELETE | `/api/v1/tasks/{id}`  | 204     | Delete a task                                |

List query parameters: `status` (`pending`, `in_progress`, `done`), `sort` (`created_at`, `updated_at`, `title`, `status`), `order` (`asc`, `desc`; default `desc`), `limit` (1-100, default 20), `offset` (>= 0). Ties on the sort field are broken by task id, so pagination is stable.

Errors: `404` unknown task, `409` data constraint violation, `422` invalid input, `503` database unavailable. All use the envelope described under [Error format](#error-format).

```bash
BASE=http://127.0.0.1:8000/api/v1/tasks

# Create
curl -i -X POST $BASE -H 'Content-Type: application/json' \
  -d '{"title": "Write the release notes"}'

# List: in-progress tasks, sorted by title, first page of 10
curl "$BASE?status=in_progress&sort=title&order=asc&limit=10&offset=0"

# Retrieve, update, delete (replace <id> with a UUID returned by the API)
curl $BASE/<id>
curl -X PATCH $BASE/<id> -H 'Content-Type: application/json' -d '{"status": "done"}'
curl -i -X DELETE $BASE/<id>

# Invalid input returns 422 with the standard error envelope
curl -X POST $BASE -H 'Content-Type: application/json' -d '{"title": "   "}'
```

## Service layer and transactions

Routes only translate HTTP to service calls. `TaskService` holds the rules (missing resources become `NotFoundError`) and owns the unit of work: it commits explicitly before the route returns, so a failed commit becomes an error response rather than a success. Failures are mapped as follows, with a rollback each time:

| Failure                                         | Result                    |
| ----------------------------------------------- | ------------------------- |
| `IntegrityError` (constraint violation)         | `409 conflict`            |
| Connection refused, timeout, pool exhaustion    | `503 service_unavailable` |
| Any other SQLAlchemy error                      | `500 database_error`      |

Clients only see generic messages; details are logged server-side.

## Configuration

Settings are read from `APP_*` environment variables or a `.env` file. See [`.env.example`](.env.example).

| Variable          | Default                      | Description                                  |
| ----------------- | ---------------------------- | -------------------------------------------- |
| `APP_NAME`        | `fastapi-production-template`| Service name                                 |
| `APP_ENVIRONMENT` | `development`                | `development`, `staging`, `production`, `test` |
| `APP_DEBUG`       | `false`                      | FastAPI debug mode                           |
| `APP_LOG_LEVEL`   | `INFO`                       | Python logging level                         |
| `APP_DATABASE_URL`| placeholder local URL        | `postgresql+asyncpg://user:password@host:port/db` |
| `APP_DB_POOL_SIZE` / `APP_DB_MAX_OVERFLOW` | `5` / `10` | Connection pool sizing          |
| `APP_DB_POOL_TIMEOUT` | `10`                     | Seconds to wait for a pooled connection      |
| `APP_DB_CONNECT_TIMEOUT` | `5`                   | Seconds to wait when opening a connection    |
| `APP_DB_ECHO`     | `false`                      | Log SQL statements                           |

The credentials in `.env.example` and `docker-compose.yml` are placeholders for
local development only. Never commit a real `.env`.

## Database architecture

- **Engine and pool.** One `AsyncEngine` per application, created in `create_app()` and stored on `app.state`. It is lazy (no connection at startup), uses `pool_pre_ping` to discard stale connections, and is disposed in the lifespan shutdown hook.
- **Sessions and transactions.** `get_session` is a FastAPI dependency that yields one `AsyncSession` per request. It commits when the handler returns and rolls back on any exception, so repositories never call `commit()`. Write operations commit through `TaskService` (see above); the dependency's commit is then a no-op.
- **Repository.** `TaskRepository` wraps typed operations (`create`, `get`, `list`, `update_status`, `delete`) and only flushes. It takes a session in its constructor, which keeps it trivial to test and to wire into future routes.
- **Task model.** `id` (UUID, generated by the application and by `gen_random_uuid()` as a server default), `title` (max 200, non-blank check), `status` (`pending`, `in_progress`, `done`; stored as VARCHAR with a CHECK constraint), `created_at` and `updated_at` (timestamptz, server-side `now()`). Indexes: `ix_tasks_status`, `ix_tasks_created_at`.
- **Failure handling.** Database errors on `/health/ready` return HTTP 503 in the standard error envelope. The cause is logged by exception type only; hosts, ports and credentials are never returned to clients.
- **Readiness vs. liveness.** `/health` never touches the database, so an orchestrator can distinguish "process alive" from "able to serve traffic".

## Migrations

```bash
uv run alembic upgrade head                              # apply all migrations
uv run alembic downgrade -1                              # revert the last migration
uv run alembic revision --autogenerate -m "describe"     # generate from model changes (review the output)
uv run alembic current                                   # show the applied revision
uv run alembic upgrade head --sql                        # print SQL without executing
```

`alembic/env.py` reads the URL from `APP_DATABASE_URL` through the same settings the application uses.

## Testing

Unit tests need no services. Integration tests need PostgreSQL (`docker compose up -d db`); if the server is unreachable they are skipped with an explicit reason.

Integration tests never use the development database. A separate `<db name>_test` database is created on the same server (override with `TEST_DATABASE_URL`), migrated with Alembic, and dropped after the session. Each test runs in a transaction that is rolled back. A dedicated test applies migrations up, down and up again against a throwaway database.

## Error format

All errors share one envelope, including validation errors, unknown routes, and unhandled exceptions (which never leak internals):

```json
{"error": {"code": "not_found", "message": "Item not found.", "details": null}}
```

Raise a subclass of `AppError` (`NotFoundError`, `ConflictError`, ...) from any route to produce one.
