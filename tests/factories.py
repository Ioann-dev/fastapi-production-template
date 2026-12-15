from typing import Any

from app.core.config import Environment, Settings

TEST_JWT_SECRET = "test-only-secret-0123456789abcdef0123456789abcdef"
PASSWORD = "correct horse battery staple"


def make_settings(**overrides: Any) -> Settings:
    """Settings with cheap Argon2 parameters so the suite stays fast."""
    values: dict[str, Any] = {
        "environment": Environment.TEST,
        "jwt_secret": TEST_JWT_SECRET,
        "argon2_time_cost": 1,
        "argon2_memory_cost_kib": 8,
        "argon2_parallelism": 1,
        # Effectively unlimited so unrelated tests never hit the limiter;
        # dedicated tests lower these explicitly.
        "rate_limit_login_per_minute": 10_000,
        "rate_limit_register_per_minute": 10_000,
        "rate_limit_refresh_per_minute": 10_000,
        "login_max_failures": 1_000,
        "log_format": "console",
    }
    values.update(overrides)
    return Settings(**values)
