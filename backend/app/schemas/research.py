from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ResearchCreate(BaseModel):
    """Request body for creating a research session."""

    question: str = Field(
        min_length=1,
        max_length=5000,
        description="Research question to investigate.",
    )


class ResearchResponse(BaseModel):
    """API response representing a research session."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question: str
    status: str
    confidence: float | None
    final_report: str | None
    created_at: datetime
    updated_at: datetime

    # Evidence-rich fields — present once research completes.
    # All nullable; existing clients are unaffected.
    research_plan: dict | None = None
    evidence: list | None = None
    findings: list | None = None
    finding_citations: list | None = None
    citations: list | None = None
    conflicts: list | None = None

    # Failure and degradation details. Nullable for rows created before the
    # failure contract existed and for successful sessions.
    error: str | None = None
    failure_reason: str | None = None
    degradations: list | None = None


class ResearchProgress(BaseModel):
    """Progress information for a research workflow."""

    completed_subquestions: int
    total_subquestions: int
    research_iterations: int
    max_research_iterations: int


class ResearchStatusResponse(BaseModel):
    """API response describing current research status and progress."""

    id: UUID
    status: str
    progress: ResearchProgress
    error: str | None
    failure_reason: str | None = None
    degradations: list = Field(default_factory=list)