from uuid import UUID

from app.core.error_sanitize import sanitize_error_message
from app.core.logging import get_logger
from app.core.research_status import (
    FAILURE_INTERNAL_ERROR,
    STATUS_COMPLETED,
)
from app.db.session import AsyncSessionLocal
from app.repositories.research_session import ResearchSessionRepository
from app.services.research import ResearchService

logger = get_logger(__name__)


def _error_fields(
    research_id: UUID,
    exc: BaseException,
) -> dict[str, str]:
    """Describe an exception without exposing its message or traceback.

    Provider exceptions can embed API keys, bearer tokens or passwords, and the
    JSON formatter renders ``exc_info`` tracebacks verbatim, so background
    logging never attaches the original exception message or traceback. The
    exception type plus the sanitized message keep a failure diagnosable.
    """

    return {
        "research_id": str(research_id),
        "error": sanitize_error_message(str(exc)) or type(exc).__name__,
        "error_type": type(exc).__name__,
    }


async def run_research_in_background(
    research_id: UUID,
) -> None:
    """Run research with a background-task-owned database session.

    Any exception is contained here so a background task can never surface as
    an unhandled API error; the session is marked failed through a second,
    independent session so the first one's failure cannot hide the update.
    """

    logger.info(
        "background_research_started",
        extra={"research_id": str(research_id)},
    )

    try:
        async with AsyncSessionLocal() as session:
            repository = ResearchSessionRepository(session)
            service = ResearchService(repository)

            await service.run_research(research_id)
    except Exception as exc:  # noqa: BLE001 - must contain every error
        error_fields = _error_fields(research_id, exc)

        # Never pass ``exc_info`` here: a traceback can embed credentials
        # even when the sanitized error field is clean.
        logger.error(
            "background_research_failed",
            extra=error_fields,
        )
        await _persist_background_failure(
            research_id,
            error_fields["error"],
        )
    else:
        logger.info(
            "background_research_completed",
            extra={"research_id": str(research_id)},
        )


async def _persist_background_failure(
    research_id: UUID,
    sanitized_error: str,
) -> None:
    """Record a background failure without ever masking a real result."""

    try:
        async with AsyncSessionLocal() as failure_session:
            failure_repo = ResearchSessionRepository(failure_session)
            failed = await failure_repo.mark_failed(
                research_id,
                error=sanitized_error,
                failure_reason=FAILURE_INTERNAL_ERROR,
            )

            if failed is None:
                logger.warning(
                    "background_research_failure_session_missing",
                    extra={"research_id": str(research_id)},
                )
                return

            if failed.status == STATUS_COMPLETED:
                logger.warning(
                    "background_research_failure_skipped_completed",
                    extra={"research_id": str(research_id)},
                )
                return

            logger.info(
                "background_research_failure_persisted",
                extra={
                    "research_id": str(research_id),
                    "status": failed.status,
                    "failure_reason": failed.failure_reason,
                },
            )
    except Exception as exc:  # noqa: BLE001 - must contain every error
        # A database error can echo a connection string, so the traceback and
        # raw message are never logged here either.
        logger.error(
            "background_research_failure_persistence_failed",
            extra=_error_fields(research_id, exc),
        )
