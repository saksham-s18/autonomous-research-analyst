"""Tests for the canonical credential-sanitising helper."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core import error_sanitize
from app.core.error_sanitize import sanitize_error_message
from app.services import background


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


def test_all_error_paths_share_the_canonical_sanitizer() -> None:
    """The graph nodes and the background runner must not fork the behaviour."""

    from app.graph import nodes

    assert nodes.sanitize_error_message is error_sanitize.sanitize_error_message
    assert background.sanitize_error_message is error_sanitize.sanitize_error_message


@pytest.mark.asyncio
async def test_planner_node_redacts_credentials_from_reported_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The graph error path must not leak a credential into persisted state."""

    from app.graph import nodes

    planner = MagicMock()
    planner.create_plan = AsyncMock(
        side_effect=RuntimeError("groq rejected Bearer sk-live-SECRET-TOKEN")
    )
    monkeypatch.setattr(nodes, "create_planner_agent", lambda: planner)

    result = await nodes.planner_node(
        {"research_id": uuid4(), "question": "Does the planner fail safely?"}
    )

    assert result["status"] == "synthesis_failed"
    assert "sk-live-SECRET-TOKEN" not in result["error"]
    assert "[REDACTED]" in result["error"]
