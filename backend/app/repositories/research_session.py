from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research_session import ResearchSession


class ResearchSessionRepository:
    """Database operations for research sessions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        question: str,
        *,
        user_id: UUID,
    ) -> ResearchSession:
        """Create and persist a new research session owned by ``user_id``."""

        research_session = ResearchSession(
            question=question,
            user_id=user_id,
        )

        self.session.add(research_session)
        await self.session.commit()
        await self.session.refresh(research_session)

        return research_session

    async def save_result(
        self,
        research_id: UUID,
        *,
        status: str,
        research_plan: dict | None,
        sources: list | None,
        evidence: list | None,
        findings: list | None,
        citations: list | None,
        finding_citations: list | None,
        conflicts: list | None,
        sufficiency_score: float | None,
        sufficiency_reasons: list | None,
        confidence: float | None,
        final_report: str | None,
    ) -> ResearchSession | None:
        """Persist the result of a research workflow."""

        research_session = await self.get_workflow_session(research_id)

        if research_session is None:
            return None

        research_session.status = status
        research_session.research_plan = research_plan
        research_session.sources = sources
        research_session.evidence = evidence
        research_session.findings = findings
        research_session.citations = citations
        research_session.finding_citations = finding_citations
        research_session.conflicts = conflicts
        research_session.sufficiency_score = sufficiency_score
        research_session.sufficiency_reasons = sufficiency_reasons
        research_session.confidence = confidence
        research_session.final_report = final_report

        await self.session.commit()
        await self.session.refresh(research_session)

        return research_session

    async def save_checkpoint(
        self,
        research_id: UUID,
        workflow_state: dict,
    ) -> ResearchSession | None:
        """Persist the current workflow state for a research session."""

        research_session = await self.get_workflow_session(research_id)

        if research_session is None:
            return None

        research_session.workflow_state = to_jsonable_python(
            workflow_state,
        )

        await self.session.commit()
        await self.session.refresh(research_session)

        return research_session

    async def get_checkpoint(
        self,
        research_id: UUID,
    ) -> dict | None:
        """Return the persisted workflow state for a research session."""

        research_session = await self.get_workflow_session(research_id)

        if research_session is None:
            return None

        return research_session.workflow_state

    async def get_by_id(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> ResearchSession | None:
        """Return a session by ID only when it belongs to ``user_id``.

        Ownership is part of the SQL predicate, so sessions owned by another
        user and legacy sessions with a NULL owner never match.
        """

        result = await self.session.execute(
            select(ResearchSession).where(
                ResearchSession.id == research_id,
                ResearchSession.user_id == user_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_workflow_session(
        self,
        research_id: UUID,
    ) -> ResearchSession | None:
        """Return a session by ID regardless of owner.

        System-scope accessor for the background workflow runner, which only
        receives IDs of sessions it was scheduled for. Request paths must use
        ``get_by_id`` so ownership stays enforced in SQL.
        """

        result = await self.session.execute(
            select(ResearchSession).where(
                ResearchSession.id == research_id,
            )
        )

        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        user_id: UUID,
    ) -> list[ResearchSession]:
        """Return the research sessions owned by ``user_id``."""

        result = await self.session.execute(
            select(ResearchSession)
            .where(ResearchSession.user_id == user_id)
            .order_by(ResearchSession.created_at.desc())
        )

        return list(result.scalars().all())

    async def delete(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> bool:
        """Delete a session owned by ``user_id`` and return whether it existed."""

        stmt = delete(ResearchSession).where(
            ResearchSession.id == research_id,
            ResearchSession.user_id == user_id,
        )

        result = await self.session.execute(stmt)

        await self.session.commit()

        return result.rowcount > 0
