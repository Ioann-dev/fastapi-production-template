# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims to follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). No release has been tagged yet.

## [Unreleased]

First release candidate, `0.1.0`.

### Added

- **Foundation:** FastAPI application factory, environment-based settings (Pydantic Settings), structured error envelope, liveness endpoint `/health`.
- **Persistence:** asynchronous SQLAlchemy 2.0 and asyncpg on PostgreSQL 16, pooled connections, Alembic migrations (`0001`-`0004`), repository layer, readiness endpoint `/health/ready`, Docker Compose database for local development.
- **REST API:** versioned task CRUD under `/api/v1/tasks` with validation, filtering, sorting, stable pagination, documented errors and OpenAPI examples; service layer with an explicit unit of work.
- **Authentication:** registration, login, refresh and logout; Argon2id password hashing; HS256 access tokens bound to a login session; single-use refresh tokens stored as SHA-256 hashes with rotation and replay detection.
- **Authorization:** `user` and `admin` roles, per-user task ownership, administrator creation through an operator CLI, safe migration path for pre-existing tasks.
- **Abuse protection:** per-IP rate limits, atomic per-account lockout, uniform authentication errors, trusted-proxy aware client address resolution.
- **Observability:** JSON structured logging, request correlation ids, secret redaction, bounded readiness check, security response headers.
- **Delivery:** multi-stage non-root Docker image with health check and graceful shutdown, Compose `app` profile, GitHub Actions workflow (lint, format, tests against PostgreSQL, dependency audit, Bandit, Gitleaks, container readiness check), Dependabot configuration.
- **Documentation:** README with architecture and data-model diagrams, API and authentication workflows, deployment requirements, trade-offs and known limitations; `SECURITY.md`.
- **Tests:** 197 automated unit and integration tests, including migration upgrade/downgrade with data preservation.

### Changed

- Task endpoints require authentication and are scoped to the owner.
- Database sessions no longer commit implicitly; services commit through one unit of work.
- Dev dependency `httpx` replaced by `httpx2` (the client Starlette's `TestClient` now prefers), which removes the deprecation warning.
- Dependency lower bounds raised to the versions the test suite is locked and verified against.

### Fixed

- CI secret scanning no longer fails on an initial push: the `gitleaks-action` built a `<first pushed commit>^..<head>` range, which does not exist for a root commit. The job now runs the official Gitleaks CLI (pinned version, verified checksum) over the full history of a complete clone.

### Security

- Production start-up fails on placeholder or short secrets, wildcard CORS, debug mode, disabled rate limiting and weak Argon2 parameters.
- API documentation endpoints are disabled in production unless explicitly enabled.
- SQL bound parameters are hidden from database error messages.

### Known limitations

See the README section "Known limitations". Notably: per-IP rate limits are per process, there is no email verification, password reset or MFA, and the CI workflow has not yet run on GitHub.

