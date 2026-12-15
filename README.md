# fastapi-production-template

A compact, production-minded reference implementation of a FastAPI backend: asynchronous PostgreSQL persistence, JWT authentication with rotating refresh tokens, role-based access control, brute-force protection, structured logging, a hardened container image and a CI pipeline.

It is an engineering reference, not a product. The domain is deliberately small (users and their tasks) so that the architecture, security decisions and tests stay readable.

## Contents

- [Highlights](#highlights)
- [Technology stack](#technology-stack)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [API](#api)
- [Authentication and authorization](#authentication-and-authorization)
- [Configuration](#configuration)
- [Database and migrations](#database-and-migrations)
- [Observability](#observability)
- [Docker and deployment](#docker-and-deployment)
- [Testing](#testing)
- [CI/CD](#cicd)
- [Security](#security)
- [Architectural decisions and trade-offs](#architectural-decisions-and-trade-offs)
- [Known limitations](#known-limitations)
- [Project layout](#project-layout)
- [License](#license)

## Highlights

- **Layered design:** routes, services, repositories and models with explicit dependency injection; business rules and transaction handling live in the service layer.
- **Async PostgreSQL 16:** SQLAlchemy 2.0 with asyncpg, pooled connections, Alembic migrations that never destroy existing data.
- **Authentication:** Argon2id password hashes, short-lived HS256 access tokens bound to a login session, single-use refresh tokens stored only as hashes, replay detection and immediate session revocation.
- **Authorization:** `user` and `admin` roles, per-user task ownership, no client-controlled privileges.
- **Abuse protection:** per-IP rate limits and atomic per-account lockout, uniform error responses that do not reveal which accounts exist.
- **Operability:** JSON logs with request correlation ids and secret redaction, separate liveness and readiness probes, graceful shutdown, fail-fast production configuration checks.
- **Delivery:** multi-stage non-root Docker image, GitHub Actions workflow, dependency and secret scanning, 197 automated tests that run against a real PostgreSQL instance.

## Technology stack

| Area | Choice |
| ---- | ------ |
| Language and runtime | Python 3.12 |
| Web framework | FastAPI, served by uvicorn |
| Validation and settings | Pydantic v2, Pydantic Settings |
| Database | PostgreSQL 16 |
| ORM and driver | SQLAlchemy 2.0 (async), asyncpg |
| Migrations | Alembic |
| Password hashing | Argon2id (`argon2-cffi`) |
| Tokens | JWT (`PyJWT`), opaque refresh tokens |
| Dependency management | uv (`uv.lock` is committed) |
| Quality | Ruff (lint and format), Pytest, pytest-asyncio |
| Security tooling | pip-audit, Bandit, Gitleaks |
| Packaging and CI | Docker (multi-stage), Docker Compose, GitHub Actions, Dependabot |

## Architecture

### Request flow

```mermaid
flowchart LR
    client([Client]) -->|HTTPS| proxy[Reverse proxy<br/>TLS, optional global rate limit]
    proxy -->|HTTP| mw

    subgraph app [Application container]
        mw[Middleware<br/>request id, access log,<br/>security headers, CORS] --> routes[Routes<br/>health, auth, users, tasks]
        routes --> deps[Dependencies<br/>rate limit, CurrentUser, AdminUser]
        deps --> services[Services<br/>AuthService, TaskService<br/>unit of work]
        services --> repos[Repositories<br/>typed queries]
        repos --> session[AsyncSession<br/>connection pool]
    end

    session --> db[(PostgreSQL 16)]
```

Each layer has one job:

| Layer | Responsibility | Must not |
| ----- | -------------- | -------- |
| Routes | HTTP mapping, request and response schemas, OpenAPI documentation | contain business rules or SQL |
| Dependencies | authentication, role checks, rate limiting, wiring | commit transactions |
| Services | business rules, ownership checks, transactions, translation of database failures into API errors | know about HTTP details |
| Repositories | typed SQL operations; flush only | commit, or make authorization decisions |
| Models and schemas | persistence mapping and public contracts | leak internal fields (such as password hashes) |

### Data model

```mermaid
erDiagram
    USERS ||--o{ REFRESH_TOKENS : "owns sessions"
    USERS ||--o{ TASKS : "owns"

    USERS {
        uuid id PK
        varchar email UK "stored lower-case"
        varchar password_hash "Argon2id"
        varchar role "user | admin"
        boolean is_active
        int failed_login_count
        timestamptz locked_until
        timestamptz created_at
        timestamptz updated_at
    }
    REFRESH_TOKENS {
        uuid id PK
        uuid user_id FK "ON DELETE CASCADE"
        uuid family_id "one login session"
        varchar token_hash UK "SHA-256 only"
        timestamptz expires_at
        timestamptz revoked_at
        timestamptz created_at
    }
    TASKS {
        uuid id PK
        uuid owner_id FK "nullable: legacy rows, ON DELETE RESTRICT"
        varchar title "1-200, not blank"
        varchar status "pending | in_progress | done"
        timestamptz created_at
        timestamptz updated_at
    }
```

Indexes: `ix_tasks_status`, `ix_tasks_created_at`, `ix_tasks_owner_id`, `ix_refresh_tokens_user_id`, `ix_refresh_tokens_family_id`, plus unique constraints on `users.email` and `refresh_tokens.token_hash`. Enumerations are `VARCHAR` plus `CHECK` constraints, which are simpler to migrate than native PostgreSQL enums.

## Quick start

Prerequisites: Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker (for PostgreSQL).

```bash
uv sync                                  # install locked dependencies
cp .env.example .env                     # local configuration (placeholder credentials)
docker compose up -d db                  # PostgreSQL 16 on 127.0.0.1:5433
uv run alembic upgrade head              # apply migrations
uv run uvicorn app.main:app --reload     # http://127.0.0.1:8000/docs
```

Check that it works:

```bash
curl http://127.0.0.1:8000/health          # liveness
curl http://127.0.0.1:8000/health/ready    # readiness (queries PostgreSQL)
```

The application also starts without a database; only `/health/ready` and the endpoints that need data depend on it. Development commands:

```bash
uv run ruff check .          # lint
uv run ruff format .         # format
uv run pytest                # all tests (needs the database from above)
uv run pytest -m "not integration"   # unit tests only
```

## API

Interactive documentation is served at `/docs` (Swagger UI), `/redoc` and `/openapi.json` outside production. All endpoints below are versioned under `/api/v1`, except the health probes.

| Method | Path | Auth | Success | Description |
| ------ | ---- | ---- | ------- | ----------- |
| GET | `/health` | none | 200 | Liveness: the process is up (never touches the database) |
| GET | `/health/ready` | none | 200 | Readiness: `SELECT 1` with a bounded timeout, 503 if the database is unavailable |
| POST | `/api/v1/auth/register` | none | 201 | Create an account (role is always `user`) |
| POST | `/api/v1/auth/login` | none | 200 | Exchange credentials for an access and a refresh token |
| POST | `/api/v1/auth/refresh` | none | 200 | Spend a refresh token, receive a new pair |
| POST | `/api/v1/auth/logout` | none | 204 | Revoke the session behind a refresh token |
| GET | `/api/v1/users/me` | user | 200 | Current user |
| GET | `/api/v1/users` | admin | 200 | List users (paginated) |
| POST | `/api/v1/tasks` | user | 201 | Create a task owned by the caller (`Location` header) |
| GET | `/api/v1/tasks` | user | 200 | List tasks with filter, sort and pagination |
| GET | `/api/v1/tasks/{id}` | user | 200 | Retrieve a task |
| PATCH | `/api/v1/tasks/{id}` | user | 200 | Partially update `title` and/or `status` |
| DELETE | `/api/v1/tasks/{id}` | user | 204 | Delete a task |

**Task listing parameters:** `status` (`pending`, `in_progress`, `done`), `sort` (`created_at`, `updated_at`, `title`, `status`), `order` (`asc`, `desc`; default `desc`), `limit` (1-100, default 20), `offset` (0 or more). Ties on the sort field are broken by task id, so pages never overlap or skip items.

**Errors** share one envelope and are documented per endpoint in OpenAPI:

```json
{"error": {"code": "not_found", "message": "Task not found.", "details": null}}
```

| Status | Code | Meaning |
| ------ | ---- | ------- |
| 401 | `unauthorized` | Missing, invalid or expired token; bad credentials |
| 403 | `forbidden` | Authenticated but the role is insufficient |
| 404 | `not_found` | Unknown task, or a task owned by another user |
| 409 | `conflict` | Duplicate email or violated data constraint |
| 422 | `validation_error` | Invalid input (submitted values are not echoed back) |
| 429 | `rate_limited` | Too many requests; see the `Retry-After` header |
| 503 | `service_unavailable` | Database unavailable |
| 500 | `internal_error` | Unexpected error; details are only in the logs |

Every response carries an `X-Request-ID` header that also appears on the matching log lines.

## Authentication and authorization

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as API
    participant D as PostgreSQL

    C->>A: POST /auth/login (email, password)
    A->>D: load user, record failure or reset counter
    A->>D: store SHA-256 of new refresh token (new session id)
    A-->>C: access token (15 min, carries session id) + refresh token (7 days)

    C->>A: GET /tasks (Bearer access token)
    A->>D: user active? session still has an active refresh token?
    A-->>C: 200 (only the caller's tasks)

    C->>A: POST /auth/refresh (refresh token)
    A->>D: UPDATE ... SET revoked_at WHERE not revoked AND not expired
    Note over A,D: One atomic statement: concurrent<br/>requests cannot both succeed
    A-->>C: new access + refresh token (same session)

    C->>A: POST /auth/refresh (the already spent token)
    A->>D: no row updated, token was already revoked: replay
    A->>D: revoke the whole session
    A-->>C: 401 (all tokens of that session stop working)

    C->>A: POST /auth/logout (refresh token)
    A->>D: revoke the session
    A-->>C: 204 (its access tokens are rejected immediately)
```

Working examples:

```bash
BASE=http://127.0.0.1:8000/api/v1

# 1. Register (password: 12-128 characters; the role is always "user")
curl -X POST $BASE/auth/register -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery"}'

# 2. Log in: returns access_token (15 min) and refresh_token (7 days)
curl -X POST $BASE/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "alice@example.com", "password": "correct horse battery"}'

# 3. Call the API
curl $BASE/users/me -H "Authorization: Bearer $ACCESS_TOKEN"
curl -X POST $BASE/tasks -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' -d '{"title": "Write the release notes"}'
curl "$BASE/tasks?status=pending&sort=title&order=asc&limit=10" \
  -H "Authorization: Bearer $ACCESS_TOKEN"

# 4. Rotate: each refresh token works exactly once
curl -X POST $BASE/auth/refresh -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH_TOKEN\"}"

# 5. Log out (always 204)
curl -X POST $BASE/auth/logout -H 'Content-Type: application/json' \
  -d "{\"refresh_token\": \"$REFRESH_TOKEN\"}"
```

In Swagger UI use **Authorize** and paste the access token.

| Role | Tasks | Users |
| ---- | ----- | ----- |
| `user` | Own tasks only; another user's task returns 404 | `GET /users/me` |
| `admin` | All tasks, including unowned legacy tasks | `GET /users`, `GET /users/me` |

Administrators are never created through the API. An operator creates one (the password is prompted, never passed as an argument):

```bash
uv run python -m app.cli create-admin --email admin@example.com
```

## Configuration

Settings come from `APP_*` environment variables or a `.env` file; see [`.env.example`](.env.example) for every variable with placeholder values.

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `APP_ENVIRONMENT` | `development` | `development`, `staging`, `production` or `test`; production enables strict validation |
| `APP_DATABASE_URL` | placeholder | `postgresql+asyncpg://user:password@host:port/db` |
| `APP_DB_POOL_SIZE`, `APP_DB_MAX_OVERFLOW` | `5`, `10` | Connection pool per process |
| `APP_DB_POOL_TIMEOUT`, `APP_DB_CONNECT_TIMEOUT` | `10`, `5` | Seconds |
| `APP_JWT_SECRET` | development placeholder | Signing secret, at least 32 characters; random in production |
| `APP_ACCESS_TOKEN_TTL_MINUTES`, `APP_REFRESH_TOKEN_TTL_DAYS` | `15`, `7` | Token lifetimes |
| `APP_ARGON2_*` | library defaults | Argon2id cost parameters |
| `APP_RATE_LIMIT_*`, `APP_LOGIN_MAX_FAILURES`, `APP_LOGIN_LOCKOUT_MINUTES` | see `.env.example` | Brute-force protection |
| `APP_TRUSTED_PROXY_COUNT` | `0` | Trusted reverse proxies for `X-Forwarded-For` |
| `APP_CORS_ALLOW_ORIGINS` | empty (CORS off) | JSON array of allowed origins |
| `APP_LOG_FORMAT`, `APP_LOG_LEVEL` | `json`, `INFO` | Logging |
| `APP_READINESS_TIMEOUT_SECONDS` | `3` | Readiness probe time limit |
| `APP_ENABLE_DOCS` | unset | Swagger/OpenAPI; off in production unless `true` |

All credentials in this repository are placeholders. `.env` is git-ignored; never commit it.

## Database and migrations

```bash
uv run alembic upgrade head                           # apply all migrations
uv run alembic downgrade -1                           # revert the last migration
uv run alembic revision --autogenerate -m "describe"  # generate from model changes (review it)
uv run alembic current                                # show the applied revision
uv run alembic check                                  # fail if models and migrations differ
uv run alembic upgrade head --sql                     # print SQL without executing
```

| Revision | Content |
| -------- | ------- |
| `0001` | `tasks` table with status and timestamps |
| `0002` | `users` and `refresh_tokens` |
| `0003` | `tasks.owner_id` (nullable, non-destructive) |
| `0004` | `users.failed_login_count` and `locked_until` |

**Existing data.** Migration `0003` adds `owner_id` as a nullable column and modifies no rows, so it is safe on a populated database. Tasks that predate ownership stay unowned: regular users cannot see them, administrators can. An operator assigns them explicitly:

```bash
uv run python -m app.cli assign-legacy-tasks --email alice@example.com
```

Downgrades drop only the columns or tables a revision added; tests verify that populated databases keep their rows across upgrade and downgrade.

**Transactions.** `get_session` yields one session per request and closes it. Services commit explicitly through one shared unit of work (`app/services/transaction.py`), which rolls back on any failure and maps database errors to API errors. A success response therefore always follows a successful commit.

## Observability

- **Logs:** one JSON object per line on stdout (`APP_LOG_FORMAT=console` for local reading). The access log records method, path, status, duration and client address; query strings and headers are never logged.
- **Correlation:** each request gets an id (a well-formed `X-Request-ID` from the caller is kept, anything else replaced). It is returned in the response, including on 500 responses, and attached to every log line.
- **Redaction:** secrets are not logged by design, and a formatter additionally scrubs JWTs, bearer values, Argon2 hashes, credentials in URLs and `password`/`token`/`secret` pairs. SQLAlchemy runs with `hide_parameters`, so bound values do not appear in database errors. Tests assert that passwords and tokens are absent from the logs of complete authentication flows.
- **Probes:** `/health` for liveness and `/health/ready` for readiness, both `no-store`.

## Docker and deployment

```
client --TLS--> reverse proxy / load balancer --HTTP--> app container(s) --> PostgreSQL 16
```

The multi-stage `Dockerfile` installs only locked production dependencies (`uv sync --locked --no-dev`) and runs as UID 10001. Its `HEALTHCHECK` calls `/health`. uvicorn is PID 1, so `SIGTERM` triggers a graceful shutdown: new connections stop, in-flight requests get up to 20 seconds, then the connection pool is closed. Keep the orchestrator's stop timeout above 20 seconds (Compose uses 30).

Run the whole stack locally with Compose (the database service on its own is unchanged; the application is an opt-in profile):

```bash
export APP_JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
docker compose --profile app up --build -d    # db -> migrate (one-shot) -> api
curl http://127.0.0.1:8000/health/ready
docker compose --profile app down
```

The `api` and `migrate` containers use a read-only root filesystem, drop all capabilities and set `no-new-privileges`. The API and database ports are published on `127.0.0.1` only. The Compose database is for local development.

### Production requirements

- Set `APP_ENVIRONMENT=production`. Startup then fails unless the JWT secret is random and at least 32 characters, database credentials are not placeholders, CORS has no `*`, debug is off, rate limiting is on and the Argon2 parameters meet the OWASP minimum.
- Inject secrets from the platform's secret store or environment, never from the image or the repository.
- Run migrations as a separate step before rolling out (`alembic upgrade head`), not at application start.
- Terminate TLS (and set HSTS) at a reverse proxy, and set `APP_TRUSTED_PROXY_COUNT` to the number of proxies in front of the app.
- Size the connection pool: each process opens up to `APP_DB_POOL_SIZE + APP_DB_MAX_OVERFLOW` connections (15 by default). Total connections are processes times that number and must stay below PostgreSQL's `max_connections`.
- Use a managed or hardened PostgreSQL with TLS, backups and monitoring.
- For strict global rate limits, add a proxy-level or shared-store limiter (see [Known limitations](#known-limitations)).

## Testing

```bash
docker compose up -d db
uv run pytest -ra
```

197 tests cover:

- **Unit:** configuration validation, token and password handling, rate limiter, log redaction, request middleware, service rules with mocked repositories.
- **Integration (real PostgreSQL):** repositories, all endpoints, authentication and authorization (cross-user access, privilege escalation, expired and forged tokens, refresh rotation, concurrent replay, logout, lockout), migrations (upgrade, downgrade and data preservation), readiness and database failure handling.

Integration tests never use the development database. A dedicated `<name>_test` database is created on the same server (override with `TEST_DATABASE_URL`), migrated with Alembic and dropped afterwards; each test starts from empty tables. Without a reachable PostgreSQL the integration tests are **skipped locally** with an explicit reason. With `REQUIRE_DATABASE=1`, as in CI, a missing database fails the run instead.

## CI/CD

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests, with read-only repository permissions:

| Job | What it does |
| --- | --- |
| `quality` | `uv lock --check`, `uv sync --locked`, `ruff check`, `ruff format --check` |
| `test` | PostgreSQL 16 service; migrations, `alembic check`, downgrade/upgrade round trip; full test suite with `REQUIRE_DATABASE=1`; fails if any test was skipped |
| `security` | `pip-audit` on the exported lockfile; Bandit static analysis |
| `secrets` | Pinned, checksum-verified Gitleaks CLI scanning the full Git history of a complete clone (works for initial pushes, later pushes and pull requests); reviewed false positives are listed by exact fingerprint in `.gitleaksignore` |
| `docker` | Builds the image (not pushed), asserts a non-root user, then starts PostgreSQL, migrates, starts the API in production mode, probes `/health/ready`, checks that API docs are hidden and that shutdown is graceful |

Installs use `--locked`, so a stale `uv.lock` fails the build. Dependabot proposes weekly updates for Python packages, GitHub Actions and the base image. The pipeline deploys nothing and publishes nothing. The workflow has been validated locally (every step's commands were executed) but its status on GitHub is only known once it has run there.

## Security

Summary of the controls; the vulnerability reporting policy is in [SECURITY.md](SECURITY.md).

- **Passwords:** Argon2id with per-hash salts and tunable cost, upgraded transparently at login; length-based policy (12-128 characters); hashing runs in a worker thread.
- **Access tokens:** HS256 with the algorithm fixed server-side (`none` and other algorithms are rejected), mandatory `exp`, `iat`, `sub`, `sid` and a token-type claim. The user and role are reloaded from the database on every request and the token's session must still be active, so logout, replay detection, expiry and deactivation take effect immediately.
- **Refresh tokens:** 384-bit random values, stored only as SHA-256 hashes, single use. Rotation is one conditional `UPDATE`, so concurrent requests cannot both succeed; presenting a spent token revokes the whole session.
- **Brute force:** per-IP sliding-window rate limits on login, register and refresh (default 10, 5 and 30 per minute) and an atomic per-account lockout (5 failures, 15 minutes). A locked account answers exactly like a wrong password.
- **Enumeration:** login and refresh failures share one message; unknown emails cost a dummy Argon2 verification to narrow timing differences.
- **Privilege escalation:** request schemas reject unknown fields, so `role`, `owner_id` and `is_active` cannot be sent. Registration always creates a `user`.
- **Ownership:** another user's task is reported as 404, not 403.
- **Configuration:** secrets are `SecretStr`; production refuses unsafe settings; API docs are off in production by default; CORS is off unless origins are listed.
- **Container:** non-root user, read-only filesystem and dropped capabilities in Compose, ports bound to localhost.
- **Supply chain:** locked and audited dependencies, Bandit, Gitleaks, Dependabot.

## Architectural decisions and trade-offs

| Decision | Why | Trade-off |
| -------- | --- | --------- |
| Services own commits through a unit of work | A failed commit becomes an error response instead of surfacing after a success status was chosen | Each service method needs the wrapper; repositories cannot be composed into one transaction across services without care |
| Access tokens carry a session id that is checked against the refresh-token table | Immediate revocation without a separate denylist or Redis | One indexed query per authenticated request; access tokens are not purely stateless |
| Opaque refresh tokens stored as SHA-256 hashes | A database leak does not yield usable tokens; the input has 384 bits of entropy so a fast hash is sufficient | No self-contained refresh tokens |
| Atomic `UPDATE ... WHERE revoked_at IS NULL` for rotation | Removes the read-then-write race under concurrency | A legitimate double-submit is treated as a replay and ends that session |
| In-process rate limiter plus database lockout | No extra infrastructure; lockout is shared across workers | Per-IP counters are per process and reset on restart |
| Cross-user access returns 404 | Does not reveal which task ids exist | Slightly less informative errors |
| Enumerations as `VARCHAR` + `CHECK` | Simple, reversible migrations | Adding a value needs a migration of the constraint |
| Nullable `tasks.owner_id` for legacy rows | Non-destructive migration of existing data | Unowned rows need an explicit operator step to be assigned |
| Offset pagination with an id tie-breaker | Simple and stable | Deep pages get slower on very large tables; keyset pagination would scale better |
| Application never runs migrations itself | Safe rolling deployments, least privilege at runtime | Deployment needs a separate migration step (provided as a Compose service and CI check) |
| No frontend, no queue, no cache | Keeps the repository focused on backend engineering | Features such as email verification or background jobs are out of scope |

## Known limitations

- **Rate limits are per process.** With several workers or replicas the effective per-IP limit multiplies, and counters reset on restart. Use a proxy-level or Redis-backed limiter for strict global limits.
- **Lockout can be abused** to temporarily lock a known email address. The lock is short, expires by itself and does not reveal that the account exists; this is the usual trade-off.
- **Registration reveals whether an email is taken** (409). Avoiding that requires email verification, which is out of scope.
- **No email verification, password reset or MFA.**
- **HS256 with a single shared secret** and no key rotation (`kid`). Rotating the secret invalidates all access tokens.
- **Refresh tokens are returned in the response body**, which suits API clients; browser applications would need a cookie-based design.
- **Authenticated requests cost one extra query** for the session check.
- **TLS, HSTS and trusted-host filtering are left to the reverse proxy.**
- **CI is unproven on GitHub until it runs there.** Third-party actions are referenced by major version tag rather than commit SHA; Dependabot keeps them current.
- **Pagination is offset-based** (see the trade-offs above).

## Project layout

```
app/
  main.py              # create_app() factory, middleware and lifespan
  cli.py               # operator commands: create-admin, assign-legacy-tasks
  api/
    router.py          # mounts routers under /api/v1
    deps.py            # dependency wiring and auth guards (CurrentUser, AdminUser)
    routes/            # health, auth, users, tasks
  core/
    config.py          # Settings and production validation
    errors.py          # AppError hierarchy and exception handlers
    security.py        # Argon2id, JWT and refresh-token helpers
    logging.py         # JSON logging, request-id context, secret redaction
    middleware.py      # request id, access log, security headers
    rate_limit.py      # sliding-window limiter
    http.py            # client address resolution behind trusted proxies
  db/                  # declarative base, engine and session, column types
  models/              # User, RefreshToken, Task
  repositories/        # typed persistence operations
  schemas/             # Pydantic request and response models
  services/            # auth, tasks and the shared unit of work
alembic/               # migration environment and revisions
tests/
  unit/                # no external services
  integration/         # real PostgreSQL
Dockerfile             # multi-stage, non-root image
docker-compose.yml     # local PostgreSQL (+ optional app profile)
.github/               # CI workflow and Dependabot configuration
```

## License

No license has been selected yet, so by default all rights are reserved. Choose one deliberately before publishing. Common options for a reference repository:

- **MIT:** short and widely recognised; permissive; no explicit patent grant.
- **Apache-2.0:** permissive with an explicit patent grant and contributor terms; a sensible default for backend code others might adopt.
- **BSD-3-Clause:** permissive, with a clause against using your name to endorse derivatives.
- **AGPL-3.0 or GPL-3.0:** copyleft; appropriate only if derivatives, including network services, must stay open.

Third-party dependencies keep their own licenses, which are distributed with the installed packages.
