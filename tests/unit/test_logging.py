import json
import logging

import pytest

from app.core.logging import ConsoleFormatter, JsonFormatter, redact, request_id_var

JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlLXZhbHVl"
ARGON = "$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHQ$aGFzaGVkdmFsdWU"


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        (f"token {JWT} rejected", JWT),
        ("Authorization: Bearer abc.def-ghi_123", "abc.def-ghi_123"),
        (f"hash was {ARGON}", ARGON),
        ("connect postgresql+asyncpg://svc:s3cr3tpw@db:5432/app", "s3cr3tpw"),
        ("password=hunter2hunter2 failed", "hunter2hunter2"),
        ('{"refresh_token": "dummy-refresh-value", "x": 1}', "dummy-refresh-value"),
        ("jwt_secret='top-secret-value'", "top-secret-value"),
    ],
)
def test_redact_removes_secrets(raw: str, secret: str) -> None:
    cleaned = redact(raw)

    assert secret not in cleaned
    assert "REDACTED" in cleaned


def test_redact_leaves_ordinary_text_alone() -> None:
    text = "GET /api/v1/tasks completed in 12.5 ms"

    assert redact(text) == text


def _record(msg: str, *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("app.test", logging.INFO, __file__, 1, msg, args, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_emits_structured_redacted_output() -> None:
    reset = request_id_var.set("req-12345678")
    try:
        line = JsonFormatter().format(
            _record("login with %s", f"password={'x' * 12}", event="demo", status=200)
        )
    finally:
        request_id_var.reset(reset)

    data = json.loads(line)
    assert data["level"] == "INFO"
    assert data["logger"] == "app.test"
    assert data["request_id"] == "req-12345678"
    assert data["event"] == "demo"
    assert data["status"] == 200
    assert "xxxxxxxxxxxx" not in line


def test_json_formatter_redacts_extra_fields_and_exceptions() -> None:
    try:
        raise RuntimeError(f"boom {JWT}")
    except RuntimeError:
        import sys

        record = _record("failed", detail=f"Bearer {JWT}")
        record.exc_info = sys.exc_info()

    line = JsonFormatter().format(record)

    assert JWT not in line
    assert "exception" in json.loads(line)


def test_console_formatter_redacts() -> None:
    text = ConsoleFormatter().format(_record("hash %s", ARGON))

    assert ARGON not in text
    assert "[-]" in text  # no request id outside a request
