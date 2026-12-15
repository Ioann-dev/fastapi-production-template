import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ServiceUnavailableError
from app.db.session import get_session

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: str
    database: str


@router.get("/health", response_model=HealthResponse, summary="Liveness check")
def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    """Process liveness. Deliberately independent of the database."""
    return HealthResponse(
        status="ok",
        service=settings.name,
        version=settings.version,
        environment=settings.environment.value,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness check (database connectivity)",
    responses={503: {"description": "Database unavailable"}},
)
async def readiness(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    response: Response,
) -> ReadinessResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        # Bounded, so a hung database cannot hang the orchestrator's probe.
        async with asyncio.timeout(settings.readiness_timeout_seconds):
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        # Log the cause server-side; never return connection details to clients.
        logger.warning("Readiness check failed: %s", type(exc).__name__)
        error = ServiceUnavailableError("Database is unavailable.")
        error.headers = {"Cache-Control": "no-store"}
        raise error from exc
    return ReadinessResponse(status="ok", database="ok")
