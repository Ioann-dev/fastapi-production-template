"""Structured (JSON) logging with request correlation and secret redaction."""

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# Last line of defense: secrets should never be logged in the first place, but
# anything that slips through (exception text, SQL errors, URLs) is scrubbed.
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # JWTs (three base64url segments starting with a JSON header)
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"), "[REDACTED_JWT]"),
    # Authorization header values
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]+"), r"\1 [REDACTED]"),
    # Argon2 hashes
    (re.compile(r"\$argon2[\w$=,+/.-]+"), "[REDACTED_HASH]"),
    # Credentials embedded in URLs: scheme://user:password@host
    (re.compile(r"(?<=://)([^/\s:@]+):[^/\s@]+@"), r"\1:[REDACTED]@"),
    # key=value / "key": "value" pairs for sensitive names
    (
        re.compile(
            r"(?i)(\"?(?:password|passwd|secret|token|access_token|refresh_token|"
            r"jwt_secret|authorization|api[_-]?key)\"?\s*[:=]\s*)"
            r"(\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
        ),
        r"\1[REDACTED]",
    ),
)

# Attributes every LogRecord has; anything else was passed through `extra=`.
_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "taskName"}


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "request_id": request_id_var.get(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                payload[key] = redact(value) if isinstance(value, str) else value
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__(
            "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
        )

    def format(self, record: logging.LogRecord) -> str:
        record.request_id = request_id_var.get() or "-"
        record.msg = redact(record.getMessage())
        record.args = None
        text = super().format(record)
        return redact(text)


def configure_logging(level: str, fmt: str) -> None:
    """Install one stdout handler on the root logger (idempotent)."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if fmt == "json" else ConsoleFormatter())
    handler._app_handler = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    # Replace only our own handler so foreign handlers (e.g. pytest's) survive.
    root.handlers[:] = [
        h for h in root.handlers if not getattr(h, "_app_handler", False)
    ]
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Route uvicorn's own records through the same handler. Its access log is
    # disabled in favour of the request middleware, which omits query strings.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
