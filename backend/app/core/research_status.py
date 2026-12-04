"""Canonical research workflow status and failure-reason vocabulary.

The status strings are persisted in ``research_sessions.status`` and returned by
the API, so they are part of the public contract and must stay stable.
``synthesis_failed`` remains the single terminal failure status; the failure
reason explains *why* a workflow ended there.
"""

STATUS_PENDING = "pending"
STATUS_PLANNING = "planning"
STATUS_RESEARCHING = "researching"
STATUS_COMPLETED = "completed"
STATUS_SYNTHESIS_FAILED = "synthesis_failed"

TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        STATUS_COMPLETED,
        STATUS_SYNTHESIS_FAILED,
    }
)

FAILURE_PLANNING_ERROR = "planning_error"
FAILURE_SEARCH_ERROR = "search_error"
FAILURE_INSUFFICIENT_EVIDENCE = "insufficient_evidence"
FAILURE_SYNTHESIS_ERROR = "synthesis_error"
FAILURE_TIMEOUT = "timeout"
FAILURE_INTERNAL_ERROR = "internal_error"

FAILURE_REASONS: frozenset[str] = frozenset(
    {
        FAILURE_PLANNING_ERROR,
        FAILURE_SEARCH_ERROR,
        FAILURE_INSUFFICIENT_EVIDENCE,
        FAILURE_SYNTHESIS_ERROR,
        FAILURE_TIMEOUT,
        FAILURE_INTERNAL_ERROR,
    }
)

# Non-fatal capability losses. A workflow can still complete, but degraded
# results must be distinguishable from a clean success.
STAGE_SYNTHESIS = "synthesis"
DEGRADATION_CONFLICT_DETECTION = "conflict_detection_failed"


def is_terminal_status(status: str | None) -> bool:
    """Return whether ``status`` ends the workflow for good."""

    return status in TERMINAL_STATUSES


def is_known_failure_reason(reason: str | None) -> bool:
    """Return whether ``reason`` is a recognised failure reason."""

    return reason in FAILURE_REASONS
