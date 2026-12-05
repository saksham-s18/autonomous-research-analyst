"""A completed run must persist its findings through the real service path."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

from app.core.research_status import STATUS_COMPLETED, STATUS_RESEARCHING
from app.db.session import AsyncSessionLocal, engine
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository
from app.services.research import ResearchService

QUESTION = "What are the effects of AI automation?"

EVIDENCE = [
    {
        "evidence_id": "E1",
        "subquestion": "What are the employment effects?",
        "claim": "AI automation changes demand for routine tasks.",
        "supporting_text": "Routine task demand fell in exposed sectors.",
        "source_url": "https://example.com/a",
        "relevance": 0.9,
        "confidence": 0.85,
        "evidence_score": 0.88,
    },
    {
        "evidence_id": "E2",
        "subquestion": "What are the employment effects?",
        "claim": "Effects differ by sector.",
        "supporting_text": "Manufacturing and services diverged.",
        "source_url": "https://example.com/b",
        "relevance": 0.8,
        "confidence": 0.8,
        "evidence_score": 0.8,
    },
]

FINDINGS = [
    {
        "claim": "AI automation changes demand for routine tasks.",
        "evidence_ids": ["E1", "E2"],
    },
    {
        "claim": "Effects differ by sector.",
        "evidence_ids": ["E2"],
    },
]

CITATIONS = [
    {"citation_id": 1, "url": "https://example.com/a"},
    {"citation_id": 2, "url": "https://example.com/b"},
]

FINAL_REPORT = "AI automation reshapes task demand [1][2]."


class _FakeResearchGraph:
    """Yield the same value chunks a real workflow streams."""

    async def astream(
        self,
        state: dict,
        stream_mode: str = "values",
    ) -> AsyncIterator[dict]:
        assert stream_mode == "values"
        assert state["question"] == QUESTION

        # LangGraph echoes the input state as its first values chunk.
        yield dict(state)

        yield {
            **state,
            "status": STATUS_RESEARCHING,
            "completed_subquestions": [
                "What are the employment effects?"
            ],
        }

        # The final chunk carries ``completed`` and the whole result payload,
        # exactly like the real synthesis node does.
        yield {
            **state,
            "status": STATUS_COMPLETED,
            "research_plan": {
                "goal": QUESTION,
                "subquestions": ["What are the employment effects?"],
            },
            "completed_subquestions": [
                "What are the employment effects?"
            ],
            "sources": [
                {"title": "Source A", "url": "https://example.com/a"},
                {"title": "Source B", "url": "https://example.com/b"},
            ],
            "evidence": EVIDENCE,
            "findings": FINDINGS,
            "citations": CITATIONS,
            "finding_citations": [[1, 2], [2]],
            "conflicts": [],
            "sufficiency_score": 0.9,
            "sufficiency_reasons": ["Evidence covers the question."],
            "confidence": 0.85,
            "draft_report": "Executive summary.",
            "final_report": FINAL_REPORT,
            "error": None,
            "failure_reason": None,
            "degradations": [],
        }


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_engine():
    yield
    await engine.dispose()


async def _create_owner() -> UUID:
    async with AsyncSessionLocal() as session:
        owner = User(
            email=f"m5_service_owner_{uuid4().hex[:12]}@example.com",
            name="M5 Service Owner",
            password_hash="not-a-real-hash",
            is_verified=True,
        )
        session.add(owner)
        await session.commit()
        await session.refresh(owner)

        return owner.id


async def _create_session(owner_id: UUID) -> UUID:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        created = await repository.create(QUESTION, user_id=owner_id)

        return created.id


async def _delete_session(owner_id: UUID, research_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.delete(research_id, user_id=owner_id)


@pytest.mark.asyncio
async def test_run_research_persists_findings_for_a_completed_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real completion sequence must store findings, not just checkpoints."""

    owner_id = await _create_owner()
    research_id = await _create_session(owner_id)

    async with AsyncSessionLocal() as service_session:
        service = ResearchService(
            ResearchSessionRepository(service_session)
        )

        monkeypatch.setattr(
            service,
            "_build_research_graph",
            lambda: _FakeResearchGraph(),
        )

        saved = await service.run_research(research_id)

        assert saved is not None
        assert saved.status == STATUS_COMPLETED

    # Read the outcome back through a completely new session, so the assertions
    # observe what the database stored and not the writing identity map.
    async with AsyncSessionLocal() as verify_session:
        repository = ResearchSessionRepository(verify_session)
        loaded = await repository.get_by_id(
            research_id,
            user_id=owner_id,
        )

        assert loaded is not None
        assert loaded.status == STATUS_COMPLETED
        assert loaded.findings == FINDINGS
        assert loaded.finding_citations == [[1, 2], [2]]
        assert loaded.citations == CITATIONS
        assert loaded.final_report == FINAL_REPORT

        # The status column and the stored checkpoint must agree.
        assert isinstance(loaded.workflow_state, dict)
        assert loaded.workflow_state["status"] == STATUS_COMPLETED
        assert loaded.workflow_state["findings"] == FINDINGS

        await repository.delete(research_id, user_id=owner_id)
