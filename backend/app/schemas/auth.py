import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, computed_field, field_validator


class UserRegisterRequest(BaseModel):
    """Payload for user registration."""

    email: EmailStr
    password: str
    name: str | None = None
    display_name: str | None = None

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long.")
        if not re.search(r"[a-z]", v):
            raise ValueError("Password must contain at least one lowercase letter.")
        if not re.search(r"[A-Z]", v):
            raise ValueError("Password must contain at least one uppercase letter.")
        if not re.search(r"\d", v):
            raise ValueError("Password must contain at least one number.")
        return v


class UserLoginRequest(BaseModel):
    """Payload for user login."""

    email: EmailStr
    password: str


class UserResponse(BaseModel):
    """Public representation of a user."""

    id: UUID
    email: str
    name: str | None = None
    is_verified: bool
    created_at: datetime

    @computed_field
    @property
    def display_name(self) -> str | None:
        return self.name

    model_config = ConfigDict(from_attributes=True)


class VerifyEmailRequest(BaseModel):
    """Payload for email verification token."""

    token: str


class ResendVerificationRequest(BaseModel):
    """Payload for resending email verification."""

    email: EmailStr


class AuthMessageResponse(BaseModel):
    """Generic authentication response message."""

    message: str
    user: UserResponse | None = None
    email_mode: str | None = None


class EmailModeResponse(BaseModel):
    """Information on current email delivery mode."""

    email_mode: str
    is_smtp_configured: bool
