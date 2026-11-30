"""Tests for email delivery configuration and console-mode safety."""

from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.email import EmailService

BASE_SETTINGS = {
    "database_url": "postgresql+asyncpg://user:pass@localhost:5432/test_db",
    "redis_url": "redis://localhost:6379/0",
}


def build_settings(**overrides: object) -> Settings:
    return Settings(**{**BASE_SETTINGS, **overrides})


def test_production_rejects_console_email_provider() -> None:
    with pytest.raises(ValidationError, match="EMAIL_PROVIDER"):
        build_settings(environment="production", email_provider="console")


def test_production_rejects_smtp_without_host() -> None:
    with pytest.raises(ValidationError, match="SMTP_HOST"):
        build_settings(environment="production", email_provider="smtp", smtp_host=None)


def test_production_accepts_configured_smtp() -> None:
    settings = build_settings(
        environment="production",
        email_provider="smtp",
        smtp_host="smtp.example.com",
    )

    assert settings.is_production is True


def test_development_allows_console_email_provider() -> None:
    settings = build_settings(environment="development", email_provider="console")

    assert settings.is_production is False


@pytest.mark.asyncio
async def test_console_delivery_prints_url_in_development(
    capsys: pytest.CaptureFixture[str],
) -> None:
    service = EmailService()
    service.settings = build_settings(environment="development", email_provider="console")

    delivered = await service.send_verification_email("dev@example.com", "dev-token")

    assert delivered is True
    assert "dev-token" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_console_delivery_fails_closed_in_production(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Even if config validation is bypassed, the token must never reach output."""

    service = EmailService()
    service.settings = MagicMock()
    service.settings.is_production = True
    service.settings.email_provider = "console"
    service.settings.smtp_host = None

    with patch("app.services.email.logger") as mock_logger:
        delivered = await service.send_verification_email(
            "user@example.com", "production-secret-token"
        )

    captured = capsys.readouterr()
    assert delivered is False
    assert "production-secret-token" not in captured.out
    assert "production-secret-token" not in captured.err
    mock_logger.error.assert_called_once()
    logged = str(mock_logger.error.call_args)
    assert "production-secret-token" not in logged
