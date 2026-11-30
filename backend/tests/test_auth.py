from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, update

from app.core.config import settings
from app.core.security import hash_token
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.user import EmailVerificationToken
from app.services.email import EmailService


@pytest_asyncio.fixture
async def auth_client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client


@pytest.mark.asyncio
async def test_register_success(auth_client: httpx.AsyncClient):
    """Scenario 1: User registration generates unverified account with email_mode."""
    unique_email = f"user_{uuid4().hex[:8]}@example.com"
    response = await auth_client.post(
        "/api/auth/register",
        json={
            "email": unique_email,
            "password": "SecurePassword123!",
            "name": "Jane Doe",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert "user" in data
    assert data["user"]["email"] == unique_email
    assert data["user"]["name"] == "Jane Doe"
    assert data["user"]["is_verified"] is False
    assert "email_mode" in data
    assert data["email_mode"] in ("console", "smtp")


@pytest.mark.asyncio
async def test_register_weak_passwords(auth_client: httpx.AsyncClient):
    """Validation test: Weak passwords rejected."""
    # Short
    res = await auth_client.post(
        "/api/auth/register",
        json={"email": "weak1@example.com", "password": "short"},
    )
    assert res.status_code == 422

    # No uppercase
    res = await auth_client.post(
        "/api/auth/register",
        json={"email": "weak2@example.com", "password": "lowercaseonly123"},
    )
    assert res.status_code == 422

    # No number
    res = await auth_client.post(
        "/api/auth/register",
        json={"email": "weak3@example.com", "password": "NoNumbersHere!"},
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_register_duplicate_email(auth_client: httpx.AsyncClient):
    """Validation test: Duplicate email addresses rejected."""
    email = f"dup_{uuid4().hex[:8]}@example.com"
    res1 = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!", "name": "First"},
    )
    assert res1.status_code == 201

    res2 = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!", "name": "Second"},
    )
    assert res2.status_code == 400
    assert "already exists" in res2.json()["detail"]


def test_verification_url_and_template():
    """Scenario 2 & 3: URL structure and HTML template generation."""
    email_service = EmailService()
    test_token = "secret-token-xyz-123"
    url = email_service.build_verification_url(test_token)

    assert "/verify-email?token=secret-token-xyz-123" in url
    assert url.startswith("http")

    html = email_service.build_verification_html(url, "Hi Jane,")
    assert "Verify Email Address" in html
    assert url in html
    assert "Hi Jane," in html
    assert "Autonomous Research Analyst" in html


@pytest.mark.asyncio
async def test_email_verification_flow_and_single_use(auth_client: httpx.AsyncClient):
    """Scenario 4, 5, 6: Token creation, successful verification, and single-use enforcement."""
    email = f"verify_{uuid4().hex[:8]}@example.com"
    reg_res = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!", "name": "To Verify"},
    )
    assert reg_res.status_code == 201
    user_id = UUID(reg_res.json()["user"]["id"])

    # Retrieve generated token from DB to ensure expiration is set ~24h ahead
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(EmailVerificationToken).where(
                EmailVerificationToken.user_id == user_id,
            )
        )
        token_record = result.scalars().first()
        assert token_record is not None
        assert token_record.used_at is None
        assert token_record.expires_at > datetime.now(UTC)

    # Insert known raw token for verification
    raw_token = f"test_token_{uuid4().hex}"
    hashed_token = hash_token(raw_token)
    async with AsyncSessionLocal() as session:
        t = EmailVerificationToken(
            user_id=user_id,
            token_hash=hashed_token,
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
        session.add(t)
        await session.commit()

    # Verify with the valid token
    verify_res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": raw_token},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["user"]["is_verified"] is True

    # Check DB record is now marked used
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(EmailVerificationToken).where(
                EmailVerificationToken.token_hash == hashed_token,
            )
        )
        updated_token = result.scalars().first()
        assert updated_token is not None
        assert updated_token.used_at is not None

    # Re-verify with same token should fail with specific message (already verified)
    re_verify_res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": raw_token},
    )
    assert re_verify_res.status_code == 400
    assert "already been verified" in re_verify_res.json()["detail"]

    # Explicit single-use check: an already-used token for an unverified user
    unver_email = f"unver_{uuid4().hex[:8]}@example.com"
    u_res = await auth_client.post(
        "/api/auth/register",
        json={"email": unver_email, "password": "Password123!"},
    )
    u_id = UUID(u_res.json()["user"]["id"])
    already_used_token = f"used_tok_{uuid4().hex}"
    async with AsyncSessionLocal() as session:
        t_used = EmailVerificationToken(
            user_id=u_id,
            token_hash=hash_token(already_used_token),
            expires_at=datetime.now(UTC) + timedelta(hours=24),
            used_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        session.add(t_used)
        await session.commit()

    used_check_res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": already_used_token},
    )
    assert used_check_res.status_code == 400
    assert "already been used" in used_check_res.json()["detail"]


@pytest.mark.asyncio
async def test_email_verification_expired_token(auth_client: httpx.AsyncClient):
    """Scenario 7: Expired tokens rejected with specific expired message."""
    email = f"expired_{uuid4().hex[:8]}@example.com"
    reg_res = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!"},
    )
    user_id = UUID(reg_res.json()["user"]["id"])

    raw_token = f"expired_token_{uuid4().hex}"
    hashed_token = hash_token(raw_token)
    async with AsyncSessionLocal() as session:
        t = EmailVerificationToken(
            user_id=user_id,
            token_hash=hashed_token,
            expires_at=datetime.now(UTC) - timedelta(hours=1),
        )
        session.add(t)
        await session.commit()

    res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": raw_token},
    )
    assert res.status_code == 400
    assert "expired" in res.json()["detail"]


@pytest.mark.asyncio
async def test_email_verification_invalid_token(auth_client: httpx.AsyncClient):
    """Scenario 8: Completely invalid token string rejected."""
    res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": "totally-bogus-token-12345"},
    )
    assert res.status_code == 400
    assert "Invalid" in res.json()["detail"]


@pytest.mark.asyncio
async def test_resend_verification_invalidates_prior_tokens(auth_client: httpx.AsyncClient):
    """Scenario 9 & 10: Resending creates fresh token and marks previous unused tokens as used/invalid."""
    email = f"resend_inv_{uuid4().hex[:8]}@example.com"
    reg_res = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!"},
    )
    user_id = UUID(reg_res.json()["user"]["id"])

    # Insert a known token
    prior_raw_token = f"prior_token_{uuid4().hex}"
    prior_hashed = hash_token(prior_raw_token)
    async with AsyncSessionLocal() as session:
        t = EmailVerificationToken(
            user_id=user_id,
            token_hash=prior_hashed,
            created_at=datetime.now(UTC) - timedelta(minutes=10),
            expires_at=datetime.now(UTC) + timedelta(hours=23),
        )
        session.add(t)
        await session.commit()

    # Backdate all existing tokens so the 60s cooldown limit is satisfied
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(EmailVerificationToken)
            .where(EmailVerificationToken.user_id == user_id)
            .values(created_at=datetime.now(UTC) - timedelta(minutes=2))
        )
        await session.commit()

    # Request a resend
    resend_res = await auth_client.post(
        "/api/auth/resend-verification",
        json={"email": email},
    )
    assert resend_res.status_code == 200
    assert resend_res.json()["email_mode"] in ("console", "smtp")

    # Verify that the prior token is now marked used_at
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(EmailVerificationToken).where(
                EmailVerificationToken.token_hash == prior_hashed,
            )
        )
        prior_record = result.scalars().first()
        assert prior_record is not None
        assert prior_record.used_at is not None

    # Trying to use the prior token must fail
    res = await auth_client.post(
        "/api/auth/verify-email",
        json={"token": prior_raw_token},
    )
    assert res.status_code == 400
    assert "already been used" in res.json()["detail"]


@pytest.mark.asyncio
async def test_resend_verification_cooldown_rate_limit(auth_client: httpx.AsyncClient):
    """Scenario 11: Resending within 60 seconds returns 429 Too Many Requests."""
    email = f"cooldown_{uuid4().hex[:8]}@example.com"
    reg_res = await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!"},
    )
    assert reg_res.status_code == 201

    # Immediate resend should trigger 60s cooldown limit
    rate_res = await auth_client.post(
        "/api/auth/resend-verification",
        json={"email": email},
    )
    assert rate_res.status_code == 429
    assert "before requesting another verification email" in rate_res.json()["detail"]


@pytest.mark.asyncio
async def test_console_mode_logging_and_printing(capsys):
    """Scenario 12: Console email mode logs and prints fallback format."""
    email_service = EmailService()
    test_email = "dev_user@example.com"

    with patch.object(email_service.settings, "email_provider", "console"):
        result = await email_service.send_verification_email(
            to_email=test_email,
            token="test-token-console-123",
            name="Developer User",
        )
        assert result is True

    captured = capsys.readouterr()
    assert "[EMAIL SERVICE — DEVELOPMENT CONSOLE MODE]" in captured.out
    assert test_email in captured.out
    assert "token=test-token-console-123" in captured.out


@pytest.mark.asyncio
async def test_smtp_mode_delivery_with_mocked_smtplib():
    """Scenario 13: SMTP provider attempts socket delivery with SSL/TLS."""
    email_service = EmailService()

    with patch.object(email_service.settings, "email_provider", "smtp"), \
         patch.object(email_service.settings, "smtp_host", "smtp.example.com"), \
         patch.object(email_service.settings, "smtp_port", 587), \
         patch.object(email_service.settings, "smtp_timeout", 10.0), \
         patch.object(email_service.settings, "smtp_username", "user@example.com"), \
         patch.object(email_service.settings, "smtp_password", "secretpass"), \
         patch.object(email_service.settings, "smtp_use_tls", True), \
         patch("smtplib.SMTP") as mock_smtp_cls:

        mock_server = MagicMock()
        mock_smtp_cls.return_value = mock_server
        mock_server.__enter__.return_value = mock_server

        success = await email_service.send_verification_email(
            to_email="test_recipient@example.com",
            token="smtp-token-abc",
            name="SMTP User",
        )

        assert success is True
        mock_smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=10.0)
        mock_server.starttls.assert_called_once()
        mock_server.login.assert_called_once_with("user@example.com", "secretpass")
        mock_server.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_get_email_mode_endpoint(auth_client: httpx.AsyncClient):
    """Scenario 14: GET /api/auth/email-mode returns mode information."""
    res = await auth_client.get("/api/auth/email-mode")
    assert res.status_code == 200
    data = res.json()
    assert "email_mode" in data
    assert "is_smtp_configured" in data
    assert data["email_mode"] in ("console", "smtp")


@pytest.mark.asyncio
async def test_login_logout_and_session_flow(auth_client: httpx.AsyncClient):
    """Session management: login, cookie lifecycle, get_me, and logout."""
    email = f"login_{uuid4().hex[:8]}@example.com"
    password = "CorrectPassword123!"
    await auth_client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": "Login User"},
    )

    # Wrong password
    bad_login = await auth_client.post(
        "/api/auth/login",
        json={"email": email, "password": "WrongPassword999!"},
    )
    assert bad_login.status_code == 401

    # Correct login
    login_res = await auth_client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login_res.status_code == 200
    assert login_res.json()["email"] == email
    # Check session cookie set
    cookie_name = settings.session_cookie_name
    assert cookie_name in login_res.cookies

    # GET /api/auth/me using the cookie
    me_res = await auth_client.get(
        "/api/auth/me",
        cookies=login_res.cookies,
    )
    assert me_res.status_code == 200
    assert me_res.json()["email"] == email

    # Logout
    logout_res = await auth_client.post(
        "/api/auth/logout",
        cookies=login_res.cookies,
    )
    assert logout_res.status_code == 200

    # Next request without valid session should fail with 401
    me_after_logout = await auth_client.get(
        "/api/auth/me",
        cookies=login_res.cookies,
    )
    assert me_after_logout.status_code == 401
