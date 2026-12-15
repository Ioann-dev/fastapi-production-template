from unittest.mock import MagicMock

import pytest

from app.core import rate_limit
from app.core.http import client_ip
from app.core.rate_limit import SlidingWindowLimiter


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    return now


def test_requests_within_the_limit_are_allowed(clock) -> None:
    limiter = SlidingWindowLimiter(3)

    assert [limiter.check("a") for _ in range(3)] == [None, None, None]


def test_request_over_the_limit_gets_retry_after(clock) -> None:
    limiter = SlidingWindowLimiter(2, window_seconds=60)
    limiter.check("a")
    clock[0] += 10
    limiter.check("a")

    retry_after = limiter.check("a")

    assert retry_after == 50  # until the oldest hit leaves the window


def test_window_slides(clock) -> None:
    limiter = SlidingWindowLimiter(1, window_seconds=60)
    limiter.check("a")
    assert limiter.check("a") is not None

    clock[0] += 61

    assert limiter.check("a") is None


def test_keys_are_independent(clock) -> None:
    limiter = SlidingWindowLimiter(1)
    limiter.check("a")

    assert limiter.check("b") is None
    assert limiter.check("a") is not None


def test_rejected_requests_do_not_extend_the_block(clock) -> None:
    limiter = SlidingWindowLimiter(1, window_seconds=60)
    limiter.check("a")
    for _ in range(20):
        clock[0] += 1
        limiter.check("a")  # rejected

    clock[0] += 41  # 61 s after the single accepted hit

    assert limiter.check("a") is None


def test_stale_keys_are_pruned(clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rate_limit, "_MAX_KEYS", 3)
    limiter = SlidingWindowLimiter(5, window_seconds=60)
    for key in "abc":
        limiter.check(key)
    clock[0] += 120

    limiter.check("d")
    limiter.check("e")

    assert set(limiter._hits) <= {"d", "e"}


def _request(peer: str | None, forwarded: str | None) -> MagicMock:
    request = MagicMock()
    request.client.host = peer
    request.client = request.client if peer else None
    request.headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return request


def test_client_ip_ignores_forwarded_header_without_trusted_proxy() -> None:
    request = _request("10.0.0.9", "1.2.3.4")

    assert client_ip(request, 0) == "10.0.0.9"


def test_client_ip_takes_entry_added_by_the_trusted_proxy() -> None:
    # A client-supplied "6.6.6.6" is further left and must be ignored.
    request = _request("10.0.0.9", "6.6.6.6, 203.0.113.7")

    assert client_ip(request, 1) == "203.0.113.7"


def test_client_ip_falls_back_to_peer_when_header_is_short_or_missing() -> None:
    assert client_ip(_request("10.0.0.9", None), 1) == "10.0.0.9"
    assert client_ip(_request("10.0.0.9", "1.1.1.1"), 2) == "10.0.0.9"
    assert client_ip(_request(None, None), 0) == "unknown"
