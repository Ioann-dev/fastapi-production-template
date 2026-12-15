from enum import StrEnum
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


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


@lru_cache
def get_settings() -> Settings:
    return Settings()
