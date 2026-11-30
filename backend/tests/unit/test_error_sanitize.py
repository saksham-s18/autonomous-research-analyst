"""Tests for the canonical credential-sanitising helper."""

from app.core.error_sanitize import sanitize_error_message


def test_sanitize_redacts_bearer_tokens() -> None:
    message = "upstream failed: Authorization: Bearer sk-live-abc123"

    sanitized = sanitize_error_message(message)

    assert "sk-live" not in sanitized
    assert "Bearer [REDACTED]" in sanitized


def test_sanitize_redacts_api_keys() -> None:
    sanitized = sanitize_error_message("call failed: gsk_live_1234567890")

    assert "gsk_live_1234567890" not in sanitized
    assert "[REDACTED_API_KEY]" in sanitized


def test_sanitize_redacts_passwords() -> None:
    sanitized = sanitize_error_message("connect failed password: hunter2")

    assert "hunter2" not in sanitized
    assert "password: [REDACTED]" in sanitized


def test_sanitize_handles_empty_message() -> None:
    assert sanitize_error_message("") == ""
