# syntax=docker/dockerfile:1

# ---- build stage: resolve and install locked, production-only dependencies ----
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /srv
COPY pyproject.toml uv.lock ./
# --locked fails if uv.lock is out of date, so images are reproducible.
RUN uv sync --locked --no-dev --no-install-project

# ---- runtime stage: no build tools, non-root user ----------------------------
FROM python:3.12-slim AS runtime
ENV PATH="/srv/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /srv
COPY --from=builder /srv/.venv /srv/.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
USER 10001:10001
EXPOSE 8000

# Liveness probe using only the standard library (no curl in the image).
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=2)"]

# Exec form so uvicorn is PID 1 and receives SIGTERM directly. In-flight
# requests get up to 20 s to finish; keep the orchestrator's stop timeout above it.
# The built-in access log is off: the request middleware logs without query strings.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--timeout-graceful-shutdown", "20", \
     "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]
