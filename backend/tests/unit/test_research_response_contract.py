"""The API response must carry finding citations to the frontend."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from app.schemas.research import ResearchResponse


class _SessionStub:
    """Minimal stand-in for the ORM model exposed by the repository."""

    def __init__(self) -> None:
        self.id = uuid4()
        self.question = "What are the effects of AI automation?"
        self.status = "completed"
        self.confidence = 0.82
        self.final_report = "Automation reshapes task demand."
        self.created_at = datetime.now(UTC)
        self.updated_at = datetime.now(UTC)
        self.research_plan = {
            "goal": "What are the effects of AI automation?",
            "subquestions": ["What are the employment effects?"],
        }
        self.evidence = [
            {
                "evidence_id": "E1",
                "subquestion": "What are the employment effects?",
                "claim": "Routine task demand fell.",
                "source_url": "https://example.com/a",
            }
        ]
        self.findings = [
            {
                "claim": "AI automation changes demand for routine tasks.",
                "evidence_ids": ["E1", "E2"],
            },
            {"claim": "Effects differ by sector.", "evidence_ids": ["E2"]},
        ]
        self.finding_citations = [[1, 2], [2]]
        self.citations = [
            {"citation_id": 1, "url": "https://example.com/a"},
            {"citation_id": 2, "url": "https://example.com/b"},
        ]
        self.conflicts = []


def _app(session: _SessionStub) -> FastAPI:
    app = FastAPI()

    @app.get("/research/{research_id}", response_model=ResearchResponse)
    async def get_research(research_id: str) -> ResearchResponse:
        return ResearchResponse.model_validate(session)

    return app


@pytest.mark.asyncio
async def test_api_serializes_finding_citations() -> None:
    """A full FastAPI serialization round-trip keeps citation numbers."""

    session = _SessionStub()

    transport = httpx.ASGITransport(app=_app(session))

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.get(f"/research/{session.id}")

    assert response.status_code == 200

    payload = response.json()

    assert payload["finding_citations"] == [[1, 2], [2]]
    assert payload["findings"] == [
        {
            "claim": "AI automation changes demand for routine tasks.",
            "evidence_ids": ["E1", "E2"],
        },
        {"claim": "Effects differ by sector.", "evidence_ids": ["E2"]},
    ]
    assert payload["citations"][0]["citation_id"] == 1

    # The field is exposed in the OpenAPI contract clients generate from.
    schema = ResearchResponse.model_json_schema()

    assert "finding_citations" in schema["properties"]


@pytest.mark.asyncio
async def test_api_serializes_missing_finding_citations_as_null() -> None:
    session = _SessionStub()
    session.finding_citations = None

    transport = httpx.ASGITransport(app=_app(session))

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.get(f"/research/{session.id}")

    assert response.status_code == 200
    assert response.json()["finding_citations"] is None
