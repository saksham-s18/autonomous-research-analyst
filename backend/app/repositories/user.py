from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import EmailVerificationToken, User, UserSession


class UserRepository:
    """Database operations for users, sessions, and verification tokens."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── Users ──────────────────────────────────────────────────
    async def create_user(
        self,
        email: str,
        password_hash: str,
        name: str | None = None,
        is_verified: bool = False,
    ) -> User:
        """Create and persist a new user."""
        user = User(
            email=email.lower().strip(),
            password_hash=password_hash,
            name=name.strip() if name else None,
            is_verified=is_verified,
        )
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def get_by_email(self, email: str) -> User | None:
        """Retrieve a user by email (case-insensitive)."""
        result = await self.session.execute(
            select(User).where(User.email == email.lower().strip())
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Retrieve a user by ID."""
        result = await self.session.execute(
            select(User).where(User.id == user_id)
        )
        return result.scalar_one_or_none()

    async def mark_verified(self, user_id: UUID) -> bool:
        """Mark a user as email verified."""
        result = await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(is_verified=True, updated_at=datetime.now(UTC))
        )
        await self.session.commit()
        return result.rowcount > 0

    # ── Sessions ───────────────────────────────────────────────
    async def create_session(
        self,
        user_id: UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> UserSession:
        """Create a user session."""
        session = UserSession(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self.session.add(session)
        await self.session.commit()
        await self.session.refresh(session)
        return session

    async def get_session_by_token_hash(self, token_hash: str) -> UserSession | None:
        """Retrieve an active session by token hash, eagerly loading the user."""
        now = datetime.now(UTC)
        result = await self.session.execute(
            select(UserSession)
            .options(selectinload(UserSession.user))
            .where(
                UserSession.token_hash == token_hash,
                UserSession.expires_at > now,
            )
        )
        return result.scalar_one_or_none()

    async def delete_session_by_token_hash(self, token_hash: str) -> bool:
        """Delete an authenticated session."""
        result = await self.session.execute(
            delete(UserSession).where(UserSession.token_hash == token_hash)
        )
        await self.session.commit()
        return result.rowcount > 0

    # ── Email Verification Tokens ──────────────────────────────
    async def create_verification_token(
        self,
        user_id: UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> EmailVerificationToken:
        """Create an email verification token record."""
        token_record = EmailVerificationToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self.session.add(token_record)
        await self.session.commit()
        await self.session.refresh(token_record)
        return token_record

    async def get_verification_token(self, token_hash: str) -> EmailVerificationToken | None:
        """Retrieve a verification token by hash."""
        result = await self.session.execute(
            select(EmailVerificationToken)
            .options(selectinload(EmailVerificationToken.user))
            .where(EmailVerificationToken.token_hash == token_hash)
        )
        return result.scalar_one_or_none()

    async def mark_verification_token_used(self, token_id: UUID) -> bool:
        """Mark a verification token as used."""
        result = await self.session.execute(
            update(EmailVerificationToken)
            .where(EmailVerificationToken.id == token_id)
            .values(used_at=datetime.now(UTC))
        )
        await self.session.commit()
        return result.rowcount > 0

    async def get_latest_verification_token_for_user(
        self,
        user_id: UUID,
    ) -> EmailVerificationToken | None:
        """Retrieve the most recently created verification token for a user."""
        result = await self.session.execute(
            select(EmailVerificationToken)
            .where(EmailVerificationToken.user_id == user_id)
            .order_by(EmailVerificationToken.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def invalidate_user_verification_tokens(
        self,
        user_id: UUID,
    ) -> int:
        """Mark all existing unconsumed verification tokens for a user as invalidated."""
        now = datetime.now(UTC)
        result = await self.session.execute(
            update(EmailVerificationToken)
            .where(
                EmailVerificationToken.user_id == user_id,
                EmailVerificationToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        await self.session.commit()
        return result.rowcount
