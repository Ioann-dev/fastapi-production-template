from enum import StrEnum
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


# Substrings that mark a value as a documentation placeholder.
_PLACEHOLDERS = ("change-me", "change_me", "changeme", "placeholder", "example")
_MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """Application settings loaded from APP_* environment variables or .env."""

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    name: str = "fastapi-production-template"
    version: str = "0.1.0"
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    log_level: str = "INFO"

    # Placeholder credentials; override via APP_DATABASE_URL.
    database_url: str = "postgresql+asyncpg://app_user:change_me@localhost:5433/app_db"
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_pool_timeout: float = Field(default=10, gt=0)
    db_connect_timeout: float = Field(default=5, gt=0)
    db_echo: bool = False

    # Authentication. The default secret is a development placeholder and is
    # rejected in production (see validate_production).
    jwt_secret: SecretStr = SecretStr("change-me-development-only-jwt-secret-value")
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_ttl_days: int = Field(default=7, ge=1, le=90)

    # Argon2id cost parameters (defaults follow argon2-cffi / RFC 9106 guidance).
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=65536, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)

    # Brute-force protection. Per-IP limits are in-process (see rate_limit.py);
    # lockout is per account and stored in PostgreSQL.
    rate_limit_enabled: bool = True
    rate_limit_login_per_minute: int = Field(default=10, ge=1)
    rate_limit_register_per_minute: int = Field(default=5, ge=1)
    rate_limit_refresh_per_minute: int = Field(default=30, ge=1)
    login_max_failures: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)
    # Number of trusted reverse proxies in front of the app (X-Forwarded-For).
    trusted_proxy_count: int = Field(default=0, ge=0)

    # Observability and operations
    log_format: Literal["json", "console"] = "json"
    readiness_timeout_seconds: float = Field(default=3, gt=0)
    # None = enabled outside production, disabled in production.
    enable_docs: bool | None = None

    # CORS is disabled unless origins are listed explicitly.
    cors_allow_origins: list[str] = []

    @model_validator(mode="after")
    def validate_production(self) -> Self:
        """Fail fast when a production deployment uses unsafe configuration."""
        secret = self.jwt_secret.get_secret_value()
        if self.environment is not Environment.PRODUCTION:
            if len(secret) < _MIN_SECRET_LENGTH:
                raise ValueError(
                    f"APP_JWT_SECRET must be at least {_MIN_SECRET_LENGTH} characters"
                )
            return self
        problems: list[str] = []
        if len(secret) < _MIN_SECRET_LENGTH or _is_placeholder(secret):
            problems.append(
                f"APP_JWT_SECRET must be a random value of at least "
                f"{_MIN_SECRET_LENGTH} characters"
            )
        if _is_placeholder(self.database_url):
            problems.append("APP_DATABASE_URL still contains placeholder credentials")
        if "*" in self.cors_allow_origins:
            problems.append("APP_CORS_ALLOW_ORIGINS must not contain '*'")
        if not self.rate_limit_enabled:
            problems.append("APP_RATE_LIMIT_ENABLED must be true")
        if self.debug:
            problems.append("APP_DEBUG must be false")
        if self.argon2_memory_cost_kib < 19456 or self.argon2_time_cost < 2:
            problems.append("Argon2 parameters are below the OWASP minimum")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


def docs_enabled(settings: Settings) -> bool:
    if settings.enable_docs is not None:
        return settings.enable_docs
    return settings.environment is not Environment.PRODUCTION


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDERS)


@lru_cache
def get_settings() -> Settings:
    return Settings()
