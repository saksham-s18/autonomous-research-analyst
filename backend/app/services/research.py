from uuid import UUID

from app.core.logging import get_logger
from app.graph.state import create_initial_research_state
from app.models.research_session import ResearchSession
from app.repositories.research_session import ResearchSessionRepository

logger = get_logger(__name__)


class ResearchService:
    """Application logic for research sessions."""

    def __init__(
        self,
        repository: ResearchSessionRepository,
    ) -> None:
        self.repository = repository


    def _build_research_graph(self):
        """Build the research workflow."""

        from app.graph.workflow import build_research_graph

        return build_research_graph()


    async def create_research_session(
        self,
        question: str,
        *,
        user_id: UUID,
    ) -> ResearchSession:
        """Create a new research session owned by ``user_id``."""

        return await self.repository.create(question, user_id=user_id)


    async def run_research(
        self,
        research_id: UUID,
    ) -> ResearchSession | None:
        """Run a research workflow for an existing research session."""

        logger.info(
            "research_run_started",
            extra={"research_id": str(research_id)},
        )

        research_session = await self.repository.get_workflow_session(
            research_id,
        )

        if research_session is None:
            logger.warning(
                "research_session_not_found",
                extra={"research_id": str(research_id)},
            )
            return None

        initial_state = create_initial_research_state(
            research_session.id,
            research_session.question,
        )

        graph = self._build_research_graph()

        result = None

        async for state in graph.astream(
            initial_state,
            stream_mode="values",
        ):
            result = state

            await self.save_research_checkpoint(
                research_session.id,
                dict(state),
            )

        if result is None:
            logger.warning(
                "research_run_yielded_no_result",
                extra={"research_id": str(research_id)},
            )
            return None

        saved = await self.save_research_result(
            research_session.id,
            status=result["status"],
            research_plan=result["research_plan"],
            sources=result["sources"],
            evidence=result["evidence"],
            findings=result.get("findings"),
            citations=result["citations"],
            finding_citations=result.get("finding_citations"),
            conflicts=result["conflicts"],
            sufficiency_score=result["sufficiency_score"],
            sufficiency_reasons=result["sufficiency_reasons"],
            confidence=result["confidence"],
            final_report=result["final_report"],
        )

        logger.info(
            "research_run_completed",
            extra={
                "research_id": str(research_id),
                "status": result["status"],
                "confidence": result.get("confidence"),
            },
        )

        return saved


    async def resume_research(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> ResearchSession | None:
        """Resume a workflow owned by ``user_id`` from its latest checkpoint."""

        logger.info(
            "research_resume_started",
            extra={"research_id": str(research_id)},
        )

        research_session = await self.get_research_session(
            research_id,
            user_id=user_id,
        )

        if research_session is None:
            logger.warning(
                "research_session_not_found",
                extra={"research_id": str(research_id)},
            )
            return None

        checkpoint = await self.get_research_checkpoint(research_id)

        if checkpoint is None:
            logger.info(
                "research_resume_no_checkpoint",
                extra={"research_id": str(research_id)},
            )
            return research_session

        graph = self._build_research_graph()

        result = None

        async for state in graph.astream(
            checkpoint,
            stream_mode="values",
        ):
            result = state

            await self.save_research_checkpoint(
                research_id,
                dict(state),
            )

        if result is None:
            logger.warning(
                "research_resume_yielded_no_result",
                extra={"research_id": str(research_id)},
            )
            return research_session

        saved = await self.save_research_result(
            research_id,
            status=result["status"],
            research_plan=result["research_plan"],
            sources=result["sources"],
            evidence=result["evidence"],
            findings=result.get("findings"),
            citations=result["citations"],
            finding_citations=result.get("finding_citations"),
            conflicts=result["conflicts"],
            sufficiency_score=result["sufficiency_score"],
            sufficiency_reasons=result["sufficiency_reasons"],
            confidence=result["confidence"],
            final_report=result["final_report"],
        )

        logger.info(
            "research_resume_completed",
            extra={
                "research_id": str(research_id),
                "status": result["status"],
                "confidence": result.get("confidence"),
            },
        )

        return saved


    async def save_research_result(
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

        return await self.repository.save_result(
            research_id,
            status=status,
            research_plan=research_plan,
            sources=sources,
            evidence=evidence,
            findings=findings,
            citations=citations,
            finding_citations=finding_citations,
            conflicts=conflicts,
            sufficiency_score=sufficiency_score,
            sufficiency_reasons=sufficiency_reasons,
            confidence=confidence,
            final_report=final_report,
        )


    async def save_research_checkpoint(
        self,
        research_id: UUID,
        workflow_state: dict,
    ) -> ResearchSession | None:
        """Persist the current workflow state for a research session."""

        logger.debug(
            "research_checkpoint_saved",
            extra={
                "research_id": str(research_id),
                "status": workflow_state.get("status"),
            },
        )

        return await self.repository.save_checkpoint(
            research_id,
            workflow_state,
        )


    async def get_research_checkpoint(
        self,
        research_id: UUID,
    ) -> dict | None:
        """Retrieve the persisted workflow state for a research session."""

        return await self.repository.get_checkpoint(research_id)

    async def get_research_status(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> dict | None:
        """Return status and progress for a session owned by ``user_id``."""

        research_session = await self.get_research_session(
            research_id,
            user_id=user_id,
        )

        if research_session is None:
            return None

        checkpoint = await self.get_research_checkpoint(research_id)

        if checkpoint is None:
            return {
                "id": research_session.id,
                "status": research_session.status,
                "progress": {
                    "completed_subquestions": 0,
                    "total_subquestions": 0,
                    "research_iterations": 0,
                    "max_research_iterations": 3,
                },
                "error": None,
            }

        research_plan = checkpoint.get("research_plan") or {}
        subquestions = research_plan.get("subquestions") or []
        completed_subquestions = checkpoint.get(
            "completed_subquestions",
            [],
        )

        return {
            "id": research_session.id,
            "status": checkpoint.get(
                "status",
                research_session.status,
            ),
            "progress": {
                "completed_subquestions": len(completed_subquestions),
                "total_subquestions": len(subquestions),
                "research_iterations": checkpoint.get(
                    "research_iterations",
                    0,
                ),
                "max_research_iterations": checkpoint.get(
                    "max_research_iterations",
                    3,
                ),
            },
            "error": checkpoint.get("error"),
        }

    async def get_research_session(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> ResearchSession | None:
        """Retrieve a session by ID only when ``user_id`` owns it."""

        return await self.repository.get_by_id(research_id, user_id=user_id)

    async def list_research_sessions(
        self,
        *,
        user_id: UUID,
    ) -> list[ResearchSession]:
        """Retrieve the sessions owned by ``user_id``."""

        return await self.repository.list(user_id=user_id)

    async def delete_research_session(
        self,
        research_id: UUID,
        *,
        user_id: UUID,
    ) -> bool:
        """Delete a session owned by ``user_id``."""

        return await self.repository.delete(research_id, user_id=user_id)
        