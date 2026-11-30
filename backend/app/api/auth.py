from fastapi import APIRouter, Depends, Request, Response, status

from app.api.dependencies import get_auth_service, get_current_user
from app.core.config import settings
from app.models.user import User
from app.schemas.auth import (
    AuthMessageResponse,
    EmailModeResponse,
    ResendVerificationRequest,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    VerifyEmailRequest,
)
from app.services.auth import AuthService

router = APIRouter(
    prefix="/auth",
    tags=["auth"],
)


@router.post(
    "/register",
    response_model=AuthMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    data: UserRegisterRequest,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuthMessageResponse:
    """Register a new user account."""
    user, _raw_token = await auth_service.register_user(
        email=data.email,
        password=data.password,
        name=data.name or data.display_name,
    )

    return AuthMessageResponse(
        message="Registration successful. Please check your email to verify your account.",
        user=UserResponse.model_validate(user),
        email_mode=auth_service.email_service.provider,
    )


@router.post(
    "/login",
    response_model=UserResponse,
)
async def login(
    data: UserLoginRequest,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> UserResponse:
    """Authenticate user and set session cookie."""
    user = await auth_service.authenticate_user(
        email=data.email,
        password=data.password,
    )

    _session, raw_token = await auth_service.create_session(user.id)

    # Set secure HttpOnly session cookie
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.session_expire_days * 86400,
        path="/",
    )

    return UserResponse.model_validate(user)


@router.post(
    "/logout",
    response_model=AuthMessageResponse,
)
async def logout(
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuthMessageResponse:
    """Log out current user and clear session cookie."""
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()

    if token:
        await auth_service.revoke_session(token)

    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
    )

    return AuthMessageResponse(message="Logged out successfully.")


@router.get(
    "/me",
    response_model=UserResponse,
)
async def get_me(
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> UserResponse:
    """Return currently authenticated user information."""
    return UserResponse.model_validate(current_user)


@router.post(
    "/verify-email",
    response_model=AuthMessageResponse,
)
async def verify_email(
    data: VerifyEmailRequest,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuthMessageResponse:
    """Verify an email address with a single-use token."""
    user = await auth_service.verify_email(data.token)

    return AuthMessageResponse(
        message="Email verified successfully. You can now use all research capabilities.",
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/resend-verification",
    response_model=AuthMessageResponse,
)
async def resend_verification(
    data: ResendVerificationRequest,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuthMessageResponse:
    """Resend a verification email to an unverified user."""
    await auth_service.resend_verification(data.email)

    return AuthMessageResponse(
        message="Verification email sent. Please check your inbox.",
        email_mode=auth_service.email_service.provider,
    )


@router.get(
    "/email-mode",
    response_model=EmailModeResponse,
)
async def get_email_mode(
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> EmailModeResponse:
    """Return current email delivery mode for UI awareness."""
    provider = auth_service.email_service.provider
    return EmailModeResponse(
        email_mode=provider,
        is_smtp_configured=(provider == "smtp"),
    )
