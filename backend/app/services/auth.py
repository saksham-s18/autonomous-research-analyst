from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import (
    generate_session_token,
    generate_verification_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.user import User, UserSession
from app.repositories.user import UserRepository
from app.services.email import EmailService

logger = get_logger(__name__)


class AuthService:
    """Business logic for authentication, verification, and sessions."""

    def __init__(
        self,
        user_repo: UserRepository,
        email_service: EmailService,
    ) -> None:
        self.user_repo = user_repo
        self.email_service = email_service

    async def register_user(
        self,
        email: str,
        password: str,
        name: str | None = None,
    ) -> tuple[User, str]:
        """Register a new user and generate an email verification token."""
        normalized_email = email.lower().strip()
        existing_user = await self.user_repo.get_by_email(normalized_email)
        if existing_user is not None:
            logger.warning(
                "registration_email_already_exists",
                extra={"email": normalized_email},
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email address already exists.",
            )

        password_hash = hash_password(password)
        user = await self.user_repo.create_user(
            email=normalized_email,
            password_hash=password_hash,
            name=name,
            is_verified=False,
        )

        raw_token = generate_verification_token()
        token_hash = hash_token(raw_token)
        expires_at = datetime.now(UTC) + timedelta(
            hours=settings.verification_token_expire_hours,
        )

        await self.user_repo.create_verification_token(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
        )

        await self.email_service.send_verification_email(
            to_email=user.email,
            token=raw_token,
            name=user.name,
        )

        logger.info(
            "user_registered",
            extra={"user_id": str(user.id), "email": user.email},
        )
        return user, raw_token

    async def authenticate_user(
        self,
        email: str,
        password: str,
    ) -> User:
        """Authenticate user credentials."""
        normalized_email = email.lower().strip()
        user = await self.user_repo.get_by_email(normalized_email)
        if user is None:
            logger.warning(
                "auth_user_not_found",
                extra={"email": normalized_email},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        if not verify_password(password, user.password_hash):
            logger.warning(
                "auth_invalid_password",
                extra={"user_id": str(user.id)},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        return user

    async def create_session(self, user_id: UUID) -> tuple[UserSession, str]:
        """Create a new authenticated user session."""
        raw_token = generate_session_token()
        token_hash = hash_token(raw_token)
        expires_at = datetime.now(UTC) + timedelta(
            days=settings.session_expire_days,
        )

        session = await self.user_repo.create_session(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )

        logger.info(
            "session_created",
            extra={"user_id": str(user_id), "session_id": str(session.id)},
        )
        return session, raw_token

    async def verify_email(self, raw_token: str) -> User:
        """Verify an email address using a single-use token."""
        token_hash = hash_token(raw_token)
        token_record = await self.user_repo.get_verification_token(token_hash)

        if token_record is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or nonexistent verification token.",
            )

        if token_record.used_at is not None:
            user = await self.user_repo.get_by_id(token_record.user_id)
            if user and user.is_verified:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This account has already been verified. You can sign in now.",
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This verification link has already been used. Please request a new one.",
            )

        now = datetime.now(UTC)
        token_expires_at = token_record.expires_at
        if token_expires_at.tzinfo is None:
            token_expires_at = token_expires_at.replace(tzinfo=UTC)

        if token_expires_at < now:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Verification token has expired. Please request a new one.",
            )

        # Mark token used
        await self.user_repo.mark_verification_token_used(token_record.id)
        # Mark user verified
        await self.user_repo.mark_verified(token_record.user_id)

        user = await self.user_repo.get_by_id(token_record.user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Associated user not found.",
            )

        logger.info(
            "email_verified",
            extra={"user_id": str(user.id), "email": user.email},
        )
        return user

    async def resend_verification(self, email: str) -> bool:
        """Issue and email a new verification token for an unverified user."""
        normalized_email = email.lower().strip()
        user = await self.user_repo.get_by_email(normalized_email)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No account found with this email address.",
            )

        if user.is_verified:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This account is already verified.",
            )

        # Check rate limit (60s cooldown between resends)
        latest_token = await self.user_repo.get_latest_verification_token_for_user(user.id)
        if latest_token is not None:
            now = datetime.now(UTC)
            created_at = latest_token.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=UTC)
            elapsed = (now - created_at).total_seconds()
            if elapsed < 60:
                cooldown_remaining = max(1, int(60 - elapsed))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Please wait {cooldown_remaining} seconds before requesting another verification email.",
                )

        # Invalidate previous unused verification tokens for this user
        await self.user_repo.invalidate_user_verification_tokens(user.id)

        raw_token = generate_verification_token()
        token_hash = hash_token(raw_token)
        expires_at = datetime.now(UTC) + timedelta(
            hours=settings.verification_token_expire_hours,
        )

        await self.user_repo.create_verification_token(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
        )

        await self.email_service.send_verification_email(
            to_email=user.email,
            token=raw_token,
            name=user.name,
        )

        logger.info(
            "verification_email_resent",
            extra={"user_id": str(user.id), "email": user.email},
        )
        return True

    async def get_user_by_session_token(self, raw_token: str) -> User | None:
        """Resolve a session token to an active user."""
        token_hash = hash_token(raw_token)
        session = await self.user_repo.get_session_by_token_hash(token_hash)
        if session is None:
            return None
        return session.user

    async def revoke_session(self, raw_token: str) -> bool:
        """Revoke an active session token."""
        token_hash = hash_token(raw_token)
        return await self.user_repo.delete_session_by_token_hash(token_hash)
