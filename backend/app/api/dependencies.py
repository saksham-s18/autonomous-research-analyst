from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db_session
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository
from app.repositories.user import UserRepository
from app.services.auth import AuthService
from app.services.email import EmailService
from app.services.research import ResearchService


async def get_research_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ResearchService:
    """Provide a research service for the current request."""

    repository = ResearchSessionRepository(session)

    return ResearchService(repository)


async def get_auth_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AuthService:
    """Provide an authentication service for the current request."""

    user_repo = UserRepository(session)
    email_service = EmailService()

    return AuthService(user_repo, email_service)


async def get_current_user(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> User:
    """Authenticate and return the current user from cookie or Authorization header."""

    # 1. Check HttpOnly cookie
    token = request.cookies.get(settings.session_cookie_name)

    # 2. Check Authorization Bearer header fallback
    if not token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    user = await auth_service.get_user_by_session_token(token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid. Please sign in again.",
        )

    return user


async def get_current_verified_user(
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> User:
    """Ensure the authenticated user has verified their email."""

    if not current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification required. Please verify your email to access research features.",
        )

    return current_user