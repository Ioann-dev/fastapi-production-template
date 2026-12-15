"""In-process sliding-window rate limiter.

State is per process: with several workers or replicas the effective limit is
multiplied accordingly. For strict global limits put a limiter at the reverse
proxy or back this class with a shared store (e.g. Redis). Per-account lockout
(see AuthService) is stored in PostgreSQL and is therefore shared.
"""

import math
import time
from collections import deque

from fastapi import Depends, Request

from app.core.config import Settings
from app.core.errors import TooManyRequestsError
from app.core.http import client_ip

_MAX_KEYS = 10_000


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> int | None:
        """Record a request. Return None if allowed, else seconds to wait."""
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(1, math.ceil(hits[0] + self.window - now))
        hits.append(now)
        if len(self._hits) > _MAX_KEYS:
            self._prune(now)
        return None

    def _prune(self, now: float) -> None:
        for key in [
            k for k, h in self._hits.items() if not h or h[-1] <= now - self.window
        ]:
            del self._hits[key]


def build_limiters(settings: Settings) -> dict[str, SlidingWindowLimiter]:
    return {
        "login": SlidingWindowLimiter(settings.rate_limit_login_per_minute),
        "register": SlidingWindowLimiter(settings.rate_limit_register_per_minute),
        "refresh": SlidingWindowLimiter(settings.rate_limit_refresh_per_minute),
    }


def rate_limit(name: str):  # type: ignore[no-untyped-def]
    """Dependency factory: limit an endpoint per client address."""

    def dependency(request: Request) -> None:
        settings: Settings = request.app.state.settings
        if not settings.rate_limit_enabled:
            return
        limiter: SlidingWindowLimiter = request.app.state.limiters[name]
        key = client_ip(request, settings.trusted_proxy_count)
        retry_after = limiter.check(key)
        if retry_after is not None:
            raise TooManyRequestsError(
                "Too many requests. Try again later.", retry_after=retry_after
            )

    return Depends(dependency)
