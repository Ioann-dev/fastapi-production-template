# fastapi-production-template

A compact FastAPI service skeleton: app factory, environment-based settings, a structured error envelope, and tests. It is an engineering reference, not a full platform.

**Stack:** Python 3.12, FastAPI, uv, Pydantic Settings, Ruff, Pytest.

## Quick start

```bash
uv sync                                  # install dependencies from uv.lock
cp .env.example .env                     # optional local configuration
uv run uvicorn app.main:app --reload     # http://127.0.0.1:8000/docs
```

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","service":"fastapi-production-template","version":"0.1.0","environment":"development"}
```

## Development

```bash
uv run ruff check .       # lint
uv run ruff format .      # format
uv run pytest             # tests
```

## Layout

```
app/
  main.py            # create_app() factory
  api/
    router.py        # aggregates route modules
    routes/health.py # GET /health
  core/
    config.py        # Settings (APP_* env vars / .env)
    errors.py        # AppError hierarchy + exception handlers
tests/
```

## Configuration

Settings are read from `APP_*` environment variables or a `.env` file. See [`.env.example`](.env.example).

| Variable          | Default                      | Description                                  |
| ----------------- | ---------------------------- | -------------------------------------------- |
| `APP_NAME`        | `fastapi-production-template`| Service name                                 |
| `APP_ENVIRONMENT` | `development`                | `development`, `staging`, `production`, `test` |
| `APP_DEBUG`       | `false`                      | FastAPI debug mode                           |
| `APP_LOG_LEVEL`   | `INFO`                       | Python logging level                         |

## Error format

All errors share one envelope, including validation errors, unknown routes, and unhandled exceptions (which never leak internals):

```json
{"error": {"code": "not_found", "message": "Item not found.", "details": null}}
```

Raise a subclass of `AppError` (`NotFoundError`, `ConflictError`, ...) from any route to produce one.
