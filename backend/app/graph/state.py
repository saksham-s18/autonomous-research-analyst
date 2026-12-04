"""Shared state for the research workflow."""

from typing import TypedDict
from uuid import UUID

from app.core.research_status import STATUS_PENDING


class ResearchPlan(TypedDict):
    """Structured research plan generated from a research question."""

    goal: str
    subquestions: list[str]


class Source(TypedDict):
    """A source discovered during research."""

    title: str
    url: str
    publisher: str | None
    published_at: str | None
    quality_score: float
    quality_category: str
    quality_reasons: list[str]


class Citation(TypedDict):
    """A citation used in the final research report."""

    citation_id: int
    url: str


class Evidence(TypedDict):
    """Evidence extracted from a research source."""

    evidence_id: str
    subquestion: str
    claim: str
    supporting_text: str
    source_url: str
    relevance: float
    confidence: float
    evidence_score: float


class ResearchFinding(TypedDict):
    """A synthesized finding linked to supporting evidence."""

    claim: str
    evidence_ids: list[str]


class Conflict(TypedDict):
    """A disagreement between pieces of research evidence."""

    topic: str
    claims: list[str]
    explanation: str
    conflict_type: str
    severity: float
    confidence: float


class SourceFailure(TypedDict):
    """A failure encountered while processing a research source."""

    url: str
    stage: str
    error_type: str
    error_message: str
    retryable: bool


class Degradation(TypedDict):
    """A non-fatal capability loss recorded during a research workflow."""

    stage: str
    reason: str
    detail: str | None


class ResearchState(TypedDict):
    """State shared across the autonomous research workflow."""

    research_id: UUID
    question: str
    status: str

    research_plan: ResearchPlan

    current_subquestion: str | None
    completed_subquestions: list[str]
    follow_up_subquestions: list[str]
    research_iterations: int
    max_research_iterations: int

    evidence: list[Evidence]
    sources: list[Source]
    citations: list[Citation]
    source_failures: list[SourceFailure]
    retry_urls: list[str]
    conflicts: list[Conflict]

    draft_report: str | None
    final_report: str | None

    confidence: float | None

    sufficiency_score: float | None
    sufficiency_reasons: list[str]

    error: str | None
    failure_reason: str | None

    degradations: list[Degradation]


def create_initial_research_state(
    research_id: UUID,
    question: str,
) -> ResearchState:
    """Create the initial state for a research workflow."""

    return {
        "research_id": research_id,
        "question": question,
        "status": STATUS_PENDING,
        "research_plan": {
            "goal": question,
            "subquestions": [],
        },
        "current_subquestion": None,
        "completed_subquestions": [],
        "follow_up_subquestions": [],
        "research_iterations": 0,
        "max_research_iterations": 3,
        "evidence": [],
        "sources": [],
        "citations": [],
        "source_failures": [],
        "retry_urls": [],
        "conflicts": [],
        "draft_report": None,
        "final_report": None,
        "confidence": None,
        "sufficiency_score": None,
        "sufficiency_reasons": [],
        "error": None,
        "failure_reason": None,
        "degradations": [],
    }