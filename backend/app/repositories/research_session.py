from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.research_status import (
    STATUS_COMPLETED,
    STATUS_PENDING,
    STATUS_PLANNING,
    STATUS_RESEARCHING,
    STATUS_SYNTHESIS_FAILED,
    is_terminal_status,
)
from app.models.research_session import ResearchSession

# Forward-only order of the non-terminal workflow statuses.
_STATUS_PROGRESS: dict[str, int] = {
    STATUS_PENDING: 0,
    STATUS_PLANNING: 1,
    STATUS_RESEARCHING: 2,
}


def _resolve_status(
    current: str | None,
    candidate: str | None,
) -> str | None:
    """Return the status to persist without ever regressing progress.

    A terminal status is never overwritten: ``completed`` is final and
    ``synthesis_failed`` only changes through an explicit recovery path, which
    no request handler exposes. Ordinary checkpoints and results also may not
    roll a claimed status (``planning``/``researching``) back to ``pending``,
    because LangGraph echoes the input state as its first values chunk after
    the session has already been claimed.
    """

    if not candidate:
        return current

    if current == STATUS_COMPLETED:
        return current

    if current == STATUS_SYNTHESIS_FAILED:
        return current

    current_rank = _STATUS_PROGRESS.get(current)
    candidate_rank = _STATUS_PROGRESS.get(candidate)

    if (
        current_rank is not None
        and candidate_rank is not None
        and candidate_rank < current_rank
    ):
        return current

    return candidate


class ResearchSessionRepository:
    """Database operations for research sessions.

    Every method owns its transaction boundary and commits before returning.
    That includes the early returns taken for an already-terminal session in
    :meth:`save_result` and :meth:`mark_failed`: those commits release the
    row lock the method took. A caller must therefore treat one repository
    call as one complete unit of work and must not leave unrelated pending
    writes in the same session, because a repository commit commits those
    writes too.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _lock_session(
        self,
        research_id: UUID,
    ) -> ResearchSession | None:
        """Load a session for writing under a ``FOR UPDATE`` row lock.

        Terminal writes and late result writes serialize on this lock instead
        of racing a read-then-write pair, so whichever transaction runs
        second sees the outcome the first one committed.
        """

        result = await self.session.execute(
            select(ResearchSession)
            .where(ResearchSession.id == research_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        return result.scalar_one_or_none()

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
        error: str | None = None,
        failure_reason: str | None = None,
        degradations: list | None = None,
    ) -> ResearchSession | None:
        """Persist the result of a research workflow.

        A failure is terminal, so a late result can never overwrite it. The
        normal completion path is different: the workflow checkpoints its
        final ``completed`` chunk before it stores the result, so the status
        column already reads ``completed`` when this write arrives. That
        payload is stored, but a result that is already stored is never
        replaced, so a late duplicate cannot erase completed findings. A
        written result also mirrors its resolved status into the checkpoint,
        so the status column and the stored checkpoint agree afterwards.
        """

        research_session = await self._lock_session(research_id)

        if research_session is None:
            return None

        # A failure is terminal: a late result must not clear it or replace
        # its metadata. Holding the row lock makes this check atomic with
        # respect to mark_failed, so the transaction that gets the lock
        # decides the final outcome.
        if research_session.status == STATUS_SYNTHESIS_FAILED:
            await self.session.commit()
            return research_session

        # The completion write lands after the final ``completed`` chunk was
        # checkpointed, so the session is already terminal here. Store the
        # payload that a completed session has not stored yet, and leave an
        # already stored result untouched so a duplicate cannot replace it.
        if (
            research_session.status == STATUS_COMPLETED
            and research_session.final_report is not None
        ):
            await self.session.commit()
            return research_session

        research_session.status = _resolve_status(
            research_session.status,
            status,
        )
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
        research_session.error = error
        research_session.failure_reason = failure_reason
        research_session.degradations = degradations

        # Keep the checkpoint's status in step with the status column: a
        # completed result must not leave the stored checkpoint claiming
        # that research is still in progress.
        checkpoint = research_session.workflow_state

        if isinstance(checkpoint, dict):
            stored_state = dict(checkpoint)
            stored_state["status"] = research_session.status
            research_session.workflow_state = to_jsonable_python(
                stored_state,
            )

        await self.session.commit()
        await self.session.refresh(research_session)

        return research_session

    async def save_checkpoint(
        self,
        research_id: UUID,
        workflow_state: dict,
    ) -> ResearchSession | None:
        """Persist the current workflow state for a research session.

        A checkpoint never regresses the status a claim already set, and the
        status stored inside the checkpoint always matches the status column.
        """

        research_session = await self.get_workflow_session(research_id)

        if research_session is None:
            return None

        resolved_status = _resolve_status(
            research_session.status,
            workflow_state.get("status"),
        )

        stored_state = dict(workflow_state)
        stored_state["status"] = resolved_status

        research_session.workflow_state = to_jsonable_python(
            stored_state,
        )

        # The checkpoint is the fine-grained progress record; the status
        # column is what list/detail endpoints read. Store the resolved status
        # in the checkpoint too, so a late "pending" snapshot cannot leave
        # the two records telling different stories.
        research_session.status = resolved_status

        if "error" in workflow_state:
            research_session.error = workflow_state.get("error")

        if "failure_reason" in workflow_state:
            research_session.failure_reason = workflow_state.get(
                "failure_reason",
            )

        if "degradations" in workflow_state:
            research_session.degradations = (
                workflow_state.get("degradations") or []
            )

        await self.session.commit()
        await self.session.refresh(research_session)

        return research_session

    async def claim_for_execution(
        self,
        research_id: UUID,
    ) -> ResearchSession | None:
        """Atomically claim a pending session for execution.

        Only a session still in ``pending`` can be claimed, so two concurrent
        runners cannot both start the same workflow. Returns ``None`` when the
        session is missing or was already claimed or finished.
        """

        stmt = (
            update(ResearchSession)
            .where(
                ResearchSession.id == research_id,
                ResearchSession.status == STATUS_PENDING,
            )
            .values(status=STATUS_PLANNING)
            .returning(ResearchSession)
            .execution_options(
                synchronize_session=False,
                populate_existing=True,
            )
        )

        result = await self.session.execute(stmt)
        claimed = result.scalar_one_or_none()

        await self.session.commit()

        return claimed

    async def mark_failed(
        self,
        research_id: UUID,
        *,
        error: str,
        failure_reason: str,
    ) -> ResearchSession | None:
        """Persist a terminal failure on the session and its checkpoint.

        Idempotent, and never overwrites a terminal session: a failure that
        arrives after success must not erase a real result, and a repeated
        failure must not rewrite the first failure's metadata.
        """

        research_session = await self._lock_session(research_id)

        if research_session is None:
            return None

        # Idempotent and terminal-safe: a completed result is never replaced
        # by a failure, and an existing failure keeps its original metadata
        # instead of having it rewritten by a later failure write.
        if is_terminal_status(research_session.status):
            await self.session.commit()
            return research_session

        research_session.status = STATUS_SYNTHESIS_FAILED
        research_session.error = error
        research_session.failure_reason = failure_reason

        checkpoint = research_session.workflow_state

        if isinstance(checkpoint, dict):
            updated_checkpoint = dict(checkpoint)
            updated_checkpoint["status"] = STATUS_SYNTHESIS_FAILED
            updated_checkpoint["error"] = error
            updated_checkpoint["failure_reason"] = failure_reason
            research_session.workflow_state = to_jsonable_python(
                updated_checkpoint,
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
