import io
import logging
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.core.logging import JsonFormatter
from app.core.research_status import (
    FAILURE_INTERNAL_ERROR,
    STATUS_COMPLETED,
    STATUS_SYNTHESIS_FAILED,
)
from app.services.background import run_research_in_background


def _mock_session() -> MagicMock:
    mock_session = MagicMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=None)

    return mock_session


def _failing_setup(
    *,
    mark_failed_result: MagicMock | None,
    mark_failed_error: Exception | None = None,
) -> tuple[MagicMock, MagicMock, MagicMock]:
    mock_session = _mock_session()
    mock_service = MagicMock()
    mock_service.run_research = AsyncMock(
        side_effect=RuntimeError("workflow blew up"),
    )

    mock_repo = MagicMock()
    mock_repo.mark_failed = AsyncMock(
        return_value=mark_failed_result,
        side_effect=mark_failed_error,
    )

    return mock_session, mock_repo, mock_service


@pytest.mark.asyncio
async def test_run_research_in_background() -> None:
    research_id = uuid4()

    mock_session = _mock_session()

    mock_service = MagicMock()
    mock_service.run_research = AsyncMock()

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ) as session_factory,
        patch(
            "app.services.background.ResearchSessionRepository",
        ) as repository_class,
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
    ):
        await run_research_in_background(research_id)

    session_factory.assert_called_once_with()
    repository_class.assert_called_once_with(mock_session)
    mock_service.run_research.assert_awaited_once_with(research_id)


@pytest.mark.asyncio
async def test_run_research_in_background_persists_failure_on_exception() -> None:
    research_id = uuid4()

    failed_session = MagicMock()
    failed_session.status = STATUS_SYNTHESIS_FAILED
    failed_session.failure_reason = FAILURE_INTERNAL_ERROR

    mock_session, mock_repo, mock_service = _failing_setup(
        mark_failed_result=failed_session,
    )

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ),
        patch(
            "app.services.background.ResearchSessionRepository",
            return_value=mock_repo,
        ),
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
        patch("app.services.background.logger") as mock_logger,
    ):
        await run_research_in_background(research_id)

    mock_logger.error.assert_any_call(
        "background_research_failed",
        extra={
            "research_id": str(research_id),
            "error": "workflow blew up",
            "error_type": "RuntimeError",
        },
    )

    # No traceback may be attached: a traceback can carry credentials.
    mock_logger.exception.assert_not_called()
    assert "exc_info" not in mock_logger.error.call_args.kwargs

    mock_repo.mark_failed.assert_awaited_once_with(
        research_id,
        error="workflow blew up",
        failure_reason=FAILURE_INTERNAL_ERROR,
    )

    mock_logger.info.assert_any_call(
        "background_research_failure_persisted",
        extra={
            "research_id": str(research_id),
            "status": STATUS_SYNTHESIS_FAILED,
            "failure_reason": FAILURE_INTERNAL_ERROR,
        },
    )


@pytest.mark.asyncio
async def test_run_research_in_background_redacts_credentials_in_failure() -> None:
    """A credential in the failure message must never be logged or persisted raw."""

    research_id = uuid4()
    secret = "sk-live-BACKGROUND-SECRET"

    failed_session = MagicMock()
    failed_session.status = STATUS_SYNTHESIS_FAILED
    failed_session.failure_reason = FAILURE_INTERNAL_ERROR

    mock_session = _mock_session()
    mock_service = MagicMock()
    mock_service.run_research = AsyncMock(
        side_effect=RuntimeError(f"provider rejected Bearer {secret}"),
    )
    mock_repo = MagicMock()
    mock_repo.mark_failed = AsyncMock(return_value=failed_session)

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ),
        patch(
            "app.services.background.ResearchSessionRepository",
            return_value=mock_repo,
        ),
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
        patch("app.services.background.logger") as mock_logger,
    ):
        await run_research_in_background(research_id)

    persisted_error = mock_repo.mark_failed.await_args.kwargs["error"]

    assert secret not in persisted_error
    assert "[REDACTED]" in persisted_error

    logged = str(mock_logger.error.call_args)
    assert secret not in logged
    assert "exc_info" not in mock_logger.error.call_args.kwargs


@pytest.mark.asyncio
async def test_rendered_json_log_never_contains_a_credential() -> None:
    """The configured JSON formatter must render no raw traceback or secret."""

    research_id = uuid4()
    secret = "sk-live-RENDERED-LOG-SECRET"

    failed_session = MagicMock()
    failed_session.status = STATUS_SYNTHESIS_FAILED
    failed_session.failure_reason = FAILURE_INTERNAL_ERROR

    mock_session = _mock_session()
    mock_service = MagicMock()
    mock_service.run_research = AsyncMock(
        side_effect=RuntimeError(f"provider rejected {secret}"),
    )
    mock_repo = MagicMock()
    mock_repo.mark_failed = AsyncMock(return_value=failed_session)

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())

    background_logger = logging.getLogger("app.services.background")
    previous_level = background_logger.level
    previous_propagate = background_logger.propagate

    background_logger.addHandler(handler)
    background_logger.setLevel(logging.DEBUG)
    background_logger.propagate = False

    try:
        with (
            patch(
                "app.services.background.AsyncSessionLocal",
                return_value=mock_session,
            ),
            patch(
                "app.services.background.ResearchSessionRepository",
                return_value=mock_repo,
            ),
            patch(
                "app.services.background.ResearchService",
                return_value=mock_service,
            ),
        ):
            await run_research_in_background(research_id)
    finally:
        background_logger.removeHandler(handler)
        background_logger.setLevel(previous_level)
        background_logger.propagate = previous_propagate

    rendered = stream.getvalue()

    assert "background_research_failed" in rendered
    assert "[REDACTED" in rendered
    assert secret not in rendered
    assert "Traceback (most recent call last)" not in rendered


@pytest.mark.asyncio
async def test_run_research_in_background_handles_missing_session() -> None:
    """A deleted session must not turn into an unhandled background error."""

    research_id = uuid4()

    mock_session, mock_repo, mock_service = _failing_setup(
        mark_failed_result=None,
    )

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ),
        patch(
            "app.services.background.ResearchSessionRepository",
            return_value=mock_repo,
        ),
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
        patch("app.services.background.logger") as mock_logger,
    ):
        await run_research_in_background(research_id)

    mock_repo.mark_failed.assert_awaited_once()
    mock_logger.warning.assert_any_call(
        "background_research_failure_session_missing",
        extra={"research_id": str(research_id)},
    )


@pytest.mark.asyncio
async def test_run_research_in_background_never_overwrites_completed_session() -> None:
    """A late exception must not turn a completed session into a failure."""

    research_id = uuid4()

    completed_session = MagicMock()
    completed_session.status = STATUS_COMPLETED
    completed_session.failure_reason = None

    mock_session, mock_repo, mock_service = _failing_setup(
        mark_failed_result=completed_session,
    )

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ),
        patch(
            "app.services.background.ResearchSessionRepository",
            return_value=mock_repo,
        ),
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
        patch("app.services.background.logger") as mock_logger,
    ):
        await run_research_in_background(research_id)

    mock_logger.warning.assert_any_call(
        "background_research_failure_skipped_completed",
        extra={"research_id": str(research_id)},
    )
    mock_repo.mark_failed.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_research_in_background_survives_persistence_failure() -> None:
    """Failing to record the failure must be logged, not raised."""

    research_id = uuid4()

    mock_session, mock_repo, mock_service = _failing_setup(
        mark_failed_result=None,
        mark_failed_error=RuntimeError("database unavailable"),
    )

    with (
        patch(
            "app.services.background.AsyncSessionLocal",
            return_value=mock_session,
        ),
        patch(
            "app.services.background.ResearchSessionRepository",
            return_value=mock_repo,
        ),
        patch(
            "app.services.background.ResearchService",
            return_value=mock_service,
        ),
        patch("app.services.background.logger") as mock_logger,
    ):
        await run_research_in_background(research_id)

    mock_logger.error.assert_any_call(
        "background_research_failure_persistence_failed",
        extra={
            "research_id": str(research_id),
            "error": "database unavailable",
            "error_type": "RuntimeError",
        },
    )
    mock_logger.exception.assert_not_called()
