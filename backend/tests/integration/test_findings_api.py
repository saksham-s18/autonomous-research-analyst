"""Completed findings must reach the API; failed runs must not leak them."""

from __future__ import annotations

from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

from app.api.dependencies import get_current_verified_user
from app.core.research_status import (
    FAILURE_SEARCH_ERROR,
    STATUS_COMPLETED,
    STATUS_RESEARCHING,
    STATUS_SYNTHESIS_FAILED,
)
from app.db.session import AsyncSessionLocal, engine
from app.main import app
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_engine():
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def findings_client():
    user_id = UUID("00000000-0000-0000-0000-000000000006")

    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            user = User(
                id=user_id,
                email="m5_findings_user@example.com",
                name="M5 Findings User",
                password_hash="fake_hash",
                is_verified=True,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)

    app.dependency_overrides[get_current_verified_user] = lambda: user

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client, user_id

    app.dependency_overrides.pop(get_current_verified_user, None)


async def _create_session(user_id: UUID) -> UUID:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        created = await repository.create(
            f"What are the effects of AI automation? {uuid4().hex[:6]}",
            user_id=user_id,
        )

        return created.id


async def _delete_session(user_id: UUID, research_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.delete(research_id, user_id=user_id)


async def _save_completed(
    research_id: UUID,
    *,
    findings: list,
    finding_citations: list,
    citations: list,
    final_report: str | None,
) -> None:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        await repository.save_result(
            research_id,
            status=STATUS_COMPLETED,
            research_plan={"goal": "Question?", "subquestions": []},
            sources=[],
            evidence=[],
            findings=findings,
            citations=citations,
            finding_citations=finding_citations,
            conflicts=[],
            sufficiency_score=0.9,
            sufficiency_reasons=[],
            confidence=0.85,
            final_report=final_report,
        )


@pytest.mark.asyncio
async def test_completed_findings_are_returned_by_the_api(
    findings_client,
) -> None:
    client, user_id = findings_client

    research_id = await _create_session(user_id)

    findings = [
        {
            "claim": "AI automation changes demand for routine tasks.",
            "evidence_ids": ["E1", "E2"],
        },
        {"claim": "Effects differ by sector.", "evidence_ids": ["E2"]},
    ]
    citations = [
        {"citation_id": 1, "url": "https://example.com/a"},
        {"citation_id": 2, "url": "https://example.com/b"},
    ]

    await _save_completed(
        research_id,
        findings=findings,
        finding_citations=[[1, 2], [2]],
        citations=citations,
        final_report="AI automation reshapes task demand [1][2].",
    )

    response = await client.get(f"/api/research/{research_id}")

    assert response.status_code == 200

    payload = response.json()

    assert payload["status"] == STATUS_COMPLETED
    assert payload["findings"] == findings
    assert payload["finding_citations"] == [[1, 2], [2]]
    assert payload["citations"] == citations
    assert payload["final_report"] == (
        "AI automation reshapes task demand [1][2]."
    )

    await _delete_session(user_id, research_id)


@pytest.mark.asyncio
async def test_failed_session_does_not_expose_stale_findings(
    findings_client,
) -> None:
    client, user_id = findings_client

    research_id = await _create_session(user_id)

    # A checkpoint written while research was still running carried findings.
    # The failure that follows must not surface them as a result.
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)

        await repository.claim_for_execution(research_id)
        await repository.save_checkpoint(
            research_id,
            {
                "status": STATUS_RESEARCHING,
                "findings": [
                    {
                        "claim": "Stale claim.",
                        "evidence_ids": ["E1"],
                    }
                ],
                "finding_citations": [[1]],
                "citations": [
                    {"citation_id": 1, "url": "https://example.com/a"}
                ],
                "final_report": "Stale report.",
                "error": None,
                "failure_reason": None,
                "degradations": [],
            },
        )

        await repository.mark_failed(
            research_id,
            error="Search service failed.",
            failure_reason=FAILURE_SEARCH_ERROR,
        )

    detail = await client.get(f"/api/research/{research_id}")
    status_response = await client.get(f"/api/research/{research_id}/status")

    assert detail.status_code == 200
    assert status_response.status_code == 200

    detail_data = detail.json()
    status_data = status_response.json()

    assert detail_data["status"] == STATUS_SYNTHESIS_FAILED
    assert detail_data["failure_reason"] == FAILURE_SEARCH_ERROR
    assert detail_data["findings"] is None
    assert detail_data["finding_citations"] is None
    assert detail_data["final_report"] is None

    assert status_data["status"] == STATUS_SYNTHESIS_FAILED
    assert status_data["failure_reason"] == FAILURE_SEARCH_ERROR

    await _delete_session(user_id, research_id)


@pytest.mark.asyncio
async def test_empty_findings_are_an_empty_list_not_null(
    findings_client,
) -> None:
    client, user_id = findings_client

    research_id = await _create_session(user_id)

    await _save_completed(
        research_id,
        findings=[],
        finding_citations=[],
        citations=[],
        final_report="Report without findings.",
    )

    response = await client.get(f"/api/research/{research_id}")

    assert response.status_code == 200

    payload = response.json()

    assert payload["status"] == STATUS_COMPLETED
    assert payload["findings"] == []
    assert payload["finding_citations"] == []
    assert payload["citations"] == []

    await _delete_session(user_id, research_id)


@pytest.mark.asyncio
async def test_repeated_retrieval_keeps_findings_and_order_stable(
    findings_client,
) -> None:
    client, user_id = findings_client

    research_id = await _create_session(user_id)

    findings = [
        {"claim": "First claim.", "evidence_ids": ["E1"]},
        {"claim": "Second claim.", "evidence_ids": ["E1", "E2"]},
    ]

    await _save_completed(
        research_id,
        findings=findings,
        finding_citations=[[1], [1, 2]],
        citations=[
            {"citation_id": 1, "url": "https://example.com/a"},
            {"citation_id": 2, "url": "https://example.com/b"},
        ],
        final_report="Report [1][2].",
    )

    first = await client.get(f"/api/research/{research_id}")
    second = await client.get(f"/api/research/{research_id}")

    assert first.status_code == 200
    assert second.status_code == 200

    first_data = first.json()
    second_data = second.json()

    assert first_data["findings"] == findings
    assert second_data["findings"] == first_data["findings"]
    assert second_data["finding_citations"] == [[1], [1, 2]]
    assert second_data["finding_citations"] == (
        first_data["finding_citations"]
    )
    assert second_data["citations"] == first_data["citations"]

    await _delete_session(user_id, research_id)
