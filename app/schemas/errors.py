from typing import Any

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(examples=["not_found"])
    message: str = Field(examples=["Task not found."])
    details: Any = None


class ErrorResponse(BaseModel):
    """Envelope returned for every error."""

    error: ErrorBody
