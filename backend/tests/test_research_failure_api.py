"""Failure details must be consistent across list, detail and status endpoints."""

from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

from app.api.dependencies import get_current_verified_user
from app.core.research_status import (
    DEGRADATION_CONFLICT_DETECTION,
    FAILURE_SEARCH_ERROR,
    STAGE_SYNTHESIS,
    STATUS_COMPLETED,
    STATUS_SYNTHESIS_FAILED,
)
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.user import User
from app.repositories.research_session import ResearchSessionRepository


@pytest_asyncio.fixture
async def m4_client():
    user_id = UUID("00000000-0000-0000-0000-000000000002")

    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            user = User(
                id=user_id,
                email="m4_failure_user@example.com",
                name="M4 Failure User",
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


async def _create_session(user_id: UUID, question: str) -> UUID:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        created = await repository.create(question, user_id=user_id)

        return created.id


async def _delete_session(user_id: UUID, research_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.delete(research_id, user_id=user_id)


@pytest.mark.asyncio
async def test_failed_session_details_are_consistent_across_endpoints(
    m4_client,
) -> None:
    client, user_id = m4_client

    research_id = await _create_session(
        user_id,
        f"What are the effects of AI automation? {uuid4().hex[:6]}",
    )

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.mark_failed(
            research_id,
            error="Search service failed for 'question'.",
            failure_reason=FAILURE_SEARCH_ERROR,
        )

    detail = await client.get(f"/api/research/{research_id}")
    status_response = await client.get(f"/api/research/{research_id}/status")
    listing = await client.get("/api/research")

    assert detail.status_code == 200
    assert status_response.status_code == 200
    assert listing.status_code == 200

    detail_data = detail.json()
    status_data = status_response.json()

    listed = {item["id"]: item for item in listing.json()}

    assert research_id.__str__() in listed

    listed_item = listed[str(research_id)]

    for payload in (detail_data, listed_item):
        assert payload["status"] == STATUS_SYNTHESIS_FAILED
        assert payload["failure_reason"] == FAILURE_SEARCH_ERROR
        assert "Search service failed" in payload["error"]

    assert status_data["status"] == detail_data["status"]
    assert status_data["failure_reason"] == detail_data["failure_reason"]
    assert status_data["error"] == detail_data["error"]

    await _delete_session(user_id, research_id)


@pytest.mark.asyncio
async def test_completed_session_keeps_degradation_visible(
    m4_client,
) -> None:
    client, user_id = m4_client

    research_id = await _create_session(
        user_id,
        f"What are the effects of AI automation? {uuid4().hex[:6]}",
    )

    degradations = [
        {
            "stage": STAGE_SYNTHESIS,
            "reason": DEGRADATION_CONFLICT_DETECTION,
            "detail": "What are the employment effects?",
        }
    ]

    async with AsyncSessionLocal() as session:
        repository = ResearchSessionRepository(session)
        await repository.save_result(
            research_id,
            status=STATUS_COMPLETED,
            research_plan={"goal": "Question?", "subquestions": []},
            sources=[],
            evidence=[],
            findings=[],
            citations=[],
            finding_citations=[],
            conflicts=[],
            sufficiency_score=0.8,
            sufficiency_reasons=[],
            confidence=0.7,
            final_report="Report.",
            error=None,
            failure_reason=None,
            degradations=degradations,
        )

    detail = await client.get(f"/api/research/{research_id}")
    status_response = await client.get(f"/api/research/{research_id}/status")

    assert detail.status_code == 200
    assert status_response.status_code == 200

    detail_data = detail.json()
    status_data = status_response.json()

    assert detail_data["status"] == STATUS_COMPLETED
    assert detail_data["failure_reason"] is None
    assert detail_data["degradations"] == degradations
    assert status_data["degradations"] == degradations

    await _delete_session(user_id, research_id)


@pytest.mark.asyncio
async def test_create_response_exposes_failure_fields(m4_client) -> None:
    client, user_id = m4_client

    with patch("app.api.research.run_research_in_background"):
        response = await client.post(
            "/api/research",
            json={"question": "What are the effects of AI automation?"},
        )

    assert response.status_code == 201

    data = response.json()

    assert data["status"] == "pending"
    assert data["error"] is None
    assert data["failure_reason"] is None
    assert data["degradations"] is None

    await _delete_session(user_id, UUID(data["id"]))
