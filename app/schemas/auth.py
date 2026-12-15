import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field

from app.models import UserRole

# Emails are compared case-insensitively, so store them lower-cased.
Email = Annotated[EmailStr, AfterValidator(lambda v: v.strip().lower())]


class RegisterRequest(BaseModel):
    """Self-registration. There is deliberately no role field: extra fields are
    rejected, so a client cannot choose its own privileges."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "email": "alice@example.com",
                    "password": "correct horse battery",  # nosec B105 - docs example
                }
            ]
        },
    )

    email: Email
    # Length-based policy (NIST SP 800-63B); the upper bound limits hashing cost.
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=512)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds.")


class UserRead(BaseModel):
    """Public user representation. Never includes the password hash."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: UserRole
    is_active: bool
    created_at: datetime
    updated_at: datetime
