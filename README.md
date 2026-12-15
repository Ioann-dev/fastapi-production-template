# fastapi-production-template

A compact FastAPI service skeleton: app factory, environment-based settings, a structured error envelope, an async PostgreSQL layer with migrations, a versioned Task REST API with a service layer, JWT authentication with role-based access control, production hardening (rate limiting, lockout, structured logging), a container image, CI, and tests. It is an engineering reference, not a full platform.

**Stack:** Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2.0 (async) with asyncpg, Alembic, Argon2id, PyJWT, uv, Pydantic Settings, Ruff, Pytest.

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
    deps.py          # dependency wiring and auth guards (CurrentUser, AdminUser)
    routes/health.py # GET /health, GET /health/ready
    routes/auth.py   # register, login, refresh, logout
    routes/users.py  # /users/me, admin user list
    routes/tasks.py  # /api/v1/tasks
  core/
    config.py        # Settings (APP_* env vars / .env)
    errors.py        # AppError hierarchy + exception handlers
    security.py      # Argon2id hashing, JWT and refresh-token helpers
    logging.py       # JSON logging, request-id context, secret redaction
    middleware.py    # request id, access log, security headers
    rate_limit.py    # sliding-window limiter (per client IP)
    http.py          # client address resolution (trusted proxies)
  schemas/           # Pydantic request/response models
  services/          # auth, tasks, shared unit of work (transaction.py)
  cli.py             # operator commands (create admin, assign legacy tasks)
  db/
    base.py          # DeclarativeBase + constraint naming convention
    session.py       # engine, session factory, get_session dependency
  models/            # User, RefreshToken, Task
  repositories/
alembic/             # migration environment and versions
Dockerfile           # multi-stage, non-root production image
docker-compose.yml   # local PostgreSQL 16 (+ optional app profile)
.github/             # CI workflow and Dependabot
tests/
  unit/              # no external services
  integration/       # real PostgreSQL (repository, migrations, readiness)
```

## Authentication workflow

All task and user endpoints require `Authorization: Bearer <access token>`. Interactive documentation: `/docs` (use **Authorize** and paste the access token).

```bash
BASE=http://127.0.0.1:8000/api/v1

# 1. Register (role is always "user"; password: 12-128 characters)
curl -X POST $BASE/auth/register -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery"}'

# 2. Log in: returns access_token (15 min) and refresh_token (7 days)
curl -X POST $BASE/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery"}'

# 3. Call the API
curl $BASE/users/me -H "Authorization: Bearer $ACCESS_TOKEN"

# 4. Rotate: each refresh token works once and yields a new pair
curl -X POST $BASE/auth/refresh -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH_TOKEN\"}"

# 5. Log out: revokes the session (always 204)
curl -X POST $BASE/auth/logout -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH_TOKEN\"}"
```

Administrators are never created through the API. Create one as an operator (the password is prompted, never passed on the command line):

```bash
uv run python -m app.cli create-admin --email admin@example.com
```

| Role    | Tasks                                      | Users                 |
| ------- | ------------------------------------------ | --------------------- |
| `user`  | Own tasks only; others' tasks return 404   | `GET /users/me`       |
| `admin` | All tasks (including unowned legacy tasks) | `GET /users`, `/me`   |

## Security decisions

- **Passwords:** Argon2id via `argon2-cffi`, with a per-hash salt and tunable cost; hashes are upgraded transparently at login when parameters change. Hashing runs in a worker thread. Length-based policy (12-128 characters); the upper bound limits hashing cost.
- **Access tokens:** HS256 JWTs with `sub`, `sid` (login session), `typ`, `iat` and mandatory `exp`. The algorithm is fixed server-side (`alg: none` and other algorithms are rejected), and the token type is checked so refresh tokens cannot be used as access tokens. The user and role are reloaded from the database on every request, so deactivation and role changes apply immediately. The token's session (`sid`, the refresh-token family) must also still be active, so logout, refresh-token replay detection and session expiry revoke access tokens **immediately**, without a denylist table: the existing refresh-token table is the source of truth, and the check is one indexed query.
- **Refresh tokens:** opaque 384-bit random values, stored only as SHA-256 hashes, single use. Rotation is a single conditional `UPDATE ... WHERE revoked_at IS NULL`, so concurrent requests with the same token cannot both succeed. Presenting a spent token revokes every token from that login (reuse detection). Logout revokes the session and is idempotent.
- **Safe errors:** login failures share one message and response for unknown email, wrong password and disabled account, and an unknown account costs a dummy Argon2 verification to narrow timing differences. Database failures return a generic 503; validation errors omit submitted values.
- **Privilege escalation:** request schemas reject unknown fields (`role`, `owner_id`, `is_active` cannot be sent). Registration always creates `user`; the role parameter exists only on an internal service method used by the CLI. Task ownership comes from the token, never from the request.
- **Ownership:** another user's task is reported as 404, not 403, so ids cannot be probed.
- **Secrets and configuration:** `APP_JWT_SECRET` is a `SecretStr`. In production the application refuses to start with a missing, short or placeholder secret, placeholder database credentials, wildcard CORS, debug mode or weak Argon2 parameters.
- **CORS:** disabled unless `APP_CORS_ALLOW_ORIGINS` lists origins; only the needed methods and headers are allowed and credentials are off (tokens travel in headers, not cookies).
- **Network:** the Compose PostgreSQL port is published on `127.0.0.1` only.
- **Transactions:** services own commits through one unit of work (`services/transaction.py`). The session dependency no longer commits, which removes the earlier redundant commit and guarantees a success response only follows a successful commit.

### Known limitations

- Per-IP rate limits are held in process memory: with several workers or replicas the effective limit is multiplied, and counters reset on restart. Use a proxy-level or Redis-backed limiter for strict global limits. Account lockout is stored in PostgreSQL and is shared.
- Account lockout can be used to deny service to a known email (a few failures lock the account for 15 minutes). This is the standard trade-off; the lock is short, expires by itself and does not reveal that an account exists.
- Access-token revocation costs one extra indexed query per authenticated request.
- Registration reveals whether an email is taken (409). Avoiding that requires email verification, which is out of scope.
- No email verification, password reset or MFA.
- HS256 uses one shared secret and no key rotation (`kid`). Rotate by changing the secret, which invalidates all access tokens.
- Reuse detection treats a legitimate double-submit of one refresh token as a replay and ends that session.

## Brute-force protection

| Layer | Scope | Default | Storage |
| ----- | ----- | ------- | ------- |
| Rate limit | per client IP, on `/auth/login`, `/auth/register`, `/auth/refresh` | 10 / 5 / 30 per minute | process memory |
| Account lockout | per account | 5 consecutive failures lock the account for 15 minutes | PostgreSQL (`users.failed_login_count`, `locked_until`) |

Over-limit requests receive `429` with a `Retry-After` header. A locked account answers exactly like a wrong password (`401`, same body), so lockout does not reveal that an account exists. The failure counter is a single atomic `UPDATE`, so parallel guesses cannot slip past it, and a successful login clears it.

The client address is the socket peer. `X-Forwarded-For` is ignored unless `APP_TRUSTED_PROXY_COUNT` is set to the number of reverse proxies in front of the app; the address added by the nearest trusted proxy is then used, because entries further left are client-controlled.

## Observability

- **Structured logs:** one JSON object per line on stdout (`APP_LOG_FORMAT=json`, the default; use `console` for local reading). Application, uvicorn and access logs share the format.
- **Correlation:** every request gets an id (`X-Request-ID`). A well-formed id sent by a caller (8-64 characters of `A-Z a-z 0-9 . _ -`) is kept, anything else is replaced, which prevents log injection. The id is returned in the response header, also on 500 responses, and attached to every log line of that request.
- **Access log:** method, path, status, duration and client address. Query strings and headers are never logged.
- **Redaction:** secrets are not logged by design, and a formatter-level filter additionally scrubs JWTs, `Bearer` values, Argon2 hashes, credentials in URLs and `password`/`token`/`secret` pairs from messages, extra fields and tracebacks. SQLAlchemy runs with `hide_parameters`, so bound values (emails, hashes) do not appear in database errors. Tests assert that passwords and tokens are absent from the log output of complete auth flows.
- **Errors:** clients receive generic messages; details stay in the logs.
- **Probes:** `GET /health` is liveness (never touches the database). `GET /health/ready` runs `SELECT 1` through the connection pool with a bounded timeout (`APP_READINESS_TIMEOUT_SECONDS`, default 3) and returns `503` when the database is unreachable or slow. Both responses are `no-store`.
- **Security headers:** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/auth/*`. HSTS and TLS belong to the reverse proxy.
- **API docs:** `/docs`, `/redoc` and `/openapi.json` are disabled in production unless `APP_ENABLE_DOCS=true`.

## Production deployment

```
client --TLS--> reverse proxy / load balancer --HTTP--> app container(s) --> PostgreSQL 16
                 (TLS, HSTS, optional global rate limit)   uvicorn, non-root
```

**Image.** The multi-stage `Dockerfile` installs only locked production dependencies (`uv sync --locked --no-dev`) and runs as UID 10001 without a shell login. Its `HEALTHCHECK` calls `/health`, and uvicorn is PID 1 (exec form) so `SIGTERM` triggers a graceful shutdown: new connections stop, in-flight requests get up to 20 seconds, then the lifespan hook closes the connection pool. Keep the orchestrator's stop timeout above 20 seconds (Compose uses 30).

**Try it with Compose** (the database service alone is unchanged; the application is an opt-in profile):

```bash
export APP_JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
docker compose --profile app up --build -d    # db -> migrate (one-shot) -> api
curl http://127.0.0.1:8000/health/ready
```

The `api` and `migrate` containers run with a read-only root filesystem, all capabilities dropped and `no-new-privileges`. The API port is published on `127.0.0.1` only.

**Production checklist**

- Set `APP_ENVIRONMENT=production`. Startup then fails fast unless the JWT secret is random and at least 32 characters, database credentials are not placeholders, CORS has no `*`, debug is off, rate limiting is on and Argon2 meets the OWASP minimum.
- Inject secrets through the platform's secret store or environment, never through the image or the repository. Generate the JWT secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- Run migrations as a separate step before rolling out (`alembic upgrade head`, as the `migrate` service does), not at application start.
- Terminate TLS at the proxy and set `APP_TRUSTED_PROXY_COUNT` to the number of proxies.
- **Connection pool:** each process opens up to `APP_DB_POOL_SIZE + APP_DB_MAX_OVERFLOW` (default 15) connections. Total connections = processes x 15 and must stay below PostgreSQL's `max_connections` (100 by default). Scale with replicas of the single-worker container, or lower the pool size.
- Use the managed or self-hosted PostgreSQL with TLS and backups; the Compose database is for local development.

## CI

`.github/workflows/ci.yml` runs on every push and pull request with read-only permissions:

| Job | What it does |
| --- | --- |
| `quality` | `uv lock --check`, `uv sync --locked`, `ruff check`, `ruff format --check` |
| `test` | PostgreSQL 16 service; `alembic upgrade head`, `alembic check`, downgrade/upgrade round trip, then the full `pytest` suite (integration tests create and drop their own database) |
| `security` | `pip-audit` on the exported lockfile, Bandit static analysis |
| `secrets` | Gitleaks over the full history |
| `docker` | Builds the image (not pushed), asserts a non-root user, smoke-tests `/health` |

Installs use `--locked`, so a stale `uv.lock` fails the build. Dependabot proposes weekly updates for Python packages, GitHub Actions and the base image. Nothing is deployed or published.

## Existing data (migration 0003)

`tasks.owner_id` is added as a nullable column and no existing row is modified, so the upgrade is non-destructive on a populated database. Tasks that predate ownership stay unowned: they are invisible to regular users and visible to administrators. An operator can then assign them to a user:

```bash
uv run python -m app.cli assign-legacy-tasks --email alice@example.com
```

Downgrading drops only the ownership link; the tasks themselves are preserved. New tasks always receive an owner from the service layer.

## API

Interactive documentation: `/docs` (Swagger UI), `/redoc`, `/openapi.json`.

| Method | Path                  | Success | Description                                  |
| ------ | --------------------- | ------- | -------------------------------------------- |
| POST   | `/api/v1/tasks`       | 201     | Create a task owned by the caller (`Location` header is set) |
| GET    | `/api/v1/tasks`       | 200     | List with filter, sort and pagination        |
| GET    | `/api/v1/tasks/{id}`  | 200     | Retrieve one task                            |
| PATCH  | `/api/v1/tasks/{id}`  | 200     | Partial update of `title` and/or `status`    |
| DELETE | `/api/v1/tasks/{id}`  | 204     | Delete a task                                |

List query parameters: `status` (`pending`, `in_progress`, `done`), `sort` (`created_at`, `updated_at`, `title`, `status`), `order` (`asc`, `desc`; default `desc`), `limit` (1-100, default 20), `offset` (>= 0). Ties on the sort field are broken by task id, so pagination is stable.

Errors: `401` missing or invalid token, `403` insufficient role, `404` unknown task (or another user's), `409` data constraint violation, `422` invalid input, `503` database unavailable. All use the envelope described under [Error format](#error-format).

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

Routes only translate HTTP to service calls. `TaskService` holds the rules (missing or foreign resources become `NotFoundError`) and owns the unit of work: it commits explicitly before the route returns, so a failed commit becomes an error response rather than a success. Failures are mapped as follows, with a rollback each time:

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
| `APP_JWT_SECRET`  | development placeholder      | Signing secret; must be random and >= 32 characters in production |
| `APP_RATE_LIMIT_*`, `APP_LOGIN_MAX_FAILURES`, `APP_LOGIN_LOCKOUT_MINUTES` | see `.env.example` | Brute-force protection |
| `APP_TRUSTED_PROXY_COUNT` | `0`                  | Trusted reverse proxies for `X-Forwarded-For` |
| `APP_LOG_FORMAT`  | `json`                       | `json` or `console`                          |
| `APP_ENABLE_DOCS` | unset                        | Swagger/OpenAPI; off in production unless `true` |

The credentials in `.env.example` and `docker-compose.yml` are placeholders for
local development only. Never commit a real `.env`.

## Database architecture

- **Engine and pool.** One `AsyncEngine` per application, created in `create_app()` and stored on `app.state`. It is lazy (no connection at startup), uses `pool_pre_ping` to discard stale connections, and is disposed in the lifespan shutdown hook.
- **Sessions and transactions.** `get_session` is a FastAPI dependency that yields one `AsyncSession` per request and closes it afterwards (rolling back anything uncommitted). Services commit explicitly, so repositories never call `commit()`.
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

```bash
uv run pytest -ra
```

Unit tests need no services. Integration tests need PostgreSQL (`docker compose up -d db`); if the server is unreachable they are skipped with an explicit reason.

Integration tests never use the development database. A separate `<db name>_test` database is created on the same server (override with `TEST_DATABASE_URL`), migrated with Alembic, and dropped after the session. Each test runs in a transaction that is rolled back. A dedicated test applies migrations up, down and up again against a throwaway database.

## License

No license file is included yet, which means the code is **all rights reserved** by default. Choose one deliberately before publishing. Common options for a portfolio or reference repository:

- **MIT**: shortest and most widely recognised; permits any use with attribution; no patent grant.
- **Apache-2.0**: permissive like MIT, plus an explicit patent grant and contributor terms; a good default for backend code that others might adopt.
- **BSD-3-Clause**: permissive like MIT, with a clause forbidding use of your name to endorse derivatives.
- **AGPL-3.0 / GPL-3.0**: copyleft; only appropriate if you want derivatives, including network services, to stay open.

For a template meant to be copied, MIT or Apache-2.0 is the usual choice. Add the chosen text as `LICENSE` and declare it in `pyproject.toml`.

## Error format

All errors share one envelope, including validation errors, unknown routes, and unhandled exceptions (which never leak internals):

```json
{"error": {"code": "not_found", "message": "Item not found.", "details": null}}
```

Raise a subclass of `AppError` (`NotFoundError`, `ConflictError`, ...) from any route to produce one.
