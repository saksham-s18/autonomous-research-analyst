"""Findings must survive a write session and a separate read session."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
import pytest_asyncio

from app.db.session import AsyncSessionLocal, engine
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository
from app.schemas.research import ResearchResponse

QUESTION = "What are the effects of AI automation?"

FINDINGS = [
    {
        "claim": "AI automation changes demand for routine tasks.",
        "evidence_ids": ["E1", "E2"],
    },
    {"claim": "Effects differ by sector.", "evidence_ids": ["E2"]},
]

CITATIONS = [
    {"citation_id": 1, "url": "https://example.com/a"},
    {"citation_id": 2, "url": "https://example.com/b"},
]

FINAL_REPORT = "AI automation reshapes task demand [1][2]."


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_engine():
    yield
    await engine.dispose()


async def _create_owner() -> UUID:
    async with AsyncSessionLocal() as session:
        owner = User(
            email=f"findings_owner_{uuid4().hex[:12]}@example.com",
            name="Findings Round Trip Owner",
            password_hash="not-a-real-hash",
            is_verified=True,
        )
        session.add(owner)
        await session.commit()
        await session.refresh(owner)

        return owner.id


async def _write_completed_result(owner_id: UUID) -> UUID:
    """Write the completed result in one session, then close that session."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        created = await repository.create(QUESTION, user_id=owner_id)

        await repository.save_result(
            created.id,
            status="completed",
            research_plan={
                "goal": QUESTION,
                "subquestions": ["What are the employment effects?"],
            },
            sources=[
                {"title": "Source A", "url": "https://example.com/a"},
                {"title": "Source B", "url": "https://example.com/b"},
            ],
            evidence=[
                {
                    "evidence_id": "E1",
                    "subquestion": "What are the employment effects?",
                    "claim": "Routine task demand fell.",
                    "supporting_text": "Exposed sectors reduced hiring.",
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
            ],
            findings=FINDINGS,
            citations=CITATIONS,
            finding_citations=[[1, 2], [2]],
            conflicts=[],
            sufficiency_score=0.9,
            sufficiency_reasons=["Evidence covers the question."],
            confidence=0.85,
            final_report=FINAL_REPORT,
        )

        return created.id


async def _read(owner_id: UUID, research_id: UUID):
    """Load the session through a brand new session and identity map."""

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        return await repository.get_by_id(research_id, user_id=owner_id)


async def _delete(owner_id: UUID, research_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.delete(research_id, user_id=owner_id)


@pytest.mark.asyncio
async def test_findings_and_citations_survive_persistence_round_trip() -> None:
    """A fresh session must load the exact findings and citation alignment."""

    owner_id = await _create_owner()
    research_id = await _write_completed_result(owner_id)

    loaded = await _read(owner_id, research_id)

    assert loaded is not None
    assert loaded.status == "completed"
    assert loaded.findings == FINDINGS
    assert loaded.finding_citations == [[1, 2], [2]]
    assert loaded.citations == CITATIONS
    assert loaded.final_report == FINAL_REPORT

    payload = ResearchResponse.model_validate(loaded).model_dump(mode="json")

    assert payload["findings"] == FINDINGS
    assert payload["finding_citations"] == [[1, 2], [2]]
    assert payload["citations"][1]["citation_id"] == 2
    assert payload["status"] == "completed"

    await _delete(owner_id, research_id)


@pytest.mark.asyncio
async def test_repeated_reads_return_the_same_findings() -> None:
    """Reads in separate sessions must return stable findings and order."""

    owner_id = await _create_owner()
    research_id = await _write_completed_result(owner_id)

    first = await _read(owner_id, research_id)
    second = await _read(owner_id, research_id)

    assert first is not None
    assert second is not None
    assert second.findings == first.findings
    assert second.finding_citations == [[1, 2], [2]]
    assert second.citations == first.citations

    await _delete(owner_id, research_id)


@pytest.mark.asyncio
async def test_repeated_result_write_cannot_replace_stored_findings() -> None:
    """A duplicate result write must keep the findings already stored."""

    owner_id = await _create_owner()
    research_id = await _write_completed_result(owner_id)

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        await repository.save_result(
            research_id,
            status="completed",
            research_plan={"goal": QUESTION, "subquestions": []},
            sources=[],
            evidence=[],
            findings=[{"claim": "Late claim.", "evidence_ids": []}],
            citations=[],
            finding_citations=[[]],
            conflicts=[],
            sufficiency_score=0.1,
            sufficiency_reasons=[],
            confidence=0.1,
            final_report="Late report.",
        )

    loaded = await _read(owner_id, research_id)

    assert loaded is not None
    assert loaded.findings == FINDINGS
    assert loaded.finding_citations == [[1, 2], [2]]
    assert loaded.final_report == FINAL_REPORT

    await _delete(owner_id, research_id)
