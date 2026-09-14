"""Unit tests for bounded concurrent evidence extraction in research_node."""

import asyncio
from uuid import uuid4
import httpx
import pytest

from app.agents.evidence import EvidenceOutput
from app.core.config import Settings
from app.graph import nodes
from app.graph.state import ResearchState


class TrackingFetcher:
    """Fetcher that simulates network delay and returns mock content."""

    def __init__(self, delays: dict[str, float] | None = None) -> None:
        self.delays = delays or {}

    async def fetch(self, url: str) -> str:
        delay = self.delays.get(url, 0.01)
        await asyncio.sleep(delay)
        if "fail-http" in url:
            raise httpx.ConnectError(f"Failed to connect to {url}")
        return f"Mock page content for {url}"


class TrackingEvidenceAgent:
    """Evidence agent that tracks concurrent executions."""

    def __init__(self, delays: dict[str, float] | None = None) -> None:
        self.delays = delays or {}
        self.current_active = 0
        self.max_active = 0
        self.lock = asyncio.Lock()

    async def extract(
        self,
        subquestion: str,
        source_url: str,
        content: str,
    ) -> EvidenceOutput:
        async with self.lock:
            self.current_active += 1
            if self.current_active > self.max_active:
                self.max_active = self.current_active

        try:
            delay = self.delays.get(source_url, 0.02)
            await asyncio.sleep(delay)

            if "fail-llm" in source_url:
                raise RuntimeError(f"Extraction failed for {source_url}")

            relevance = 0.0 if "zero-rel" in source_url else 0.85

            return EvidenceOutput(
                claim=f"Claim extracted from {source_url}",
                supporting_text=f"Quote from {source_url}",
                relevance=relevance,
                confidence=0.9,
            )
        finally:
            async with self.lock:
                self.current_active -= 1


def _create_test_state(subquestions: list[str]) -> ResearchState:
    return {
        "research_id": str(uuid4()),
        "question": "Test question?",
        "status": "researching",
        "research_plan": {
            "goal": "Test goal",
            "subquestions": subquestions,
        },
        "current_subquestion": subquestions[0],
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
    }


class StaticResearcher:
    def __init__(self, urls: list[str]) -> None:
        self.urls = urls

    async def research(self, subquestion: str, max_results: int = 5) -> list[dict]:
        return [
            {"title": f"Title for {u}", "url": u, "snippet": f"Snippet for {u}"}
            for u in self.urls
        ]


@pytest.mark.asyncio
async def test_concurrency_limit_is_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that concurrent extractions do not exceed settings.evidence_max_concurrency."""
    urls = [
        "https://example.com/source1",
        "https://example.com/source2",
        "https://example.com/source3",
        "https://example.com/source4",
    ]

    agent = TrackingEvidenceAgent(delays={u: 0.05 for u in urls})
    fetcher = TrackingFetcher()

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 2)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    assert agent.max_active == 2
    assert len(result["evidence"]) == 4


@pytest.mark.asyncio
async def test_sequential_mode_concurrency_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """When evidence_max_concurrency=1, extractions run strictly one at a time."""
    urls = [
        "https://example.com/source1",
        "https://example.com/source2",
        "https://example.com/source3",
    ]

    agent = TrackingEvidenceAgent(delays={u: 0.03 for u in urls})
    fetcher = TrackingFetcher()

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 1)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    assert agent.max_active == 1
    assert len(result["evidence"]) == 3
    # Check deterministic sequential IDs
    assert [e["evidence_id"] for e in result["evidence"]] == ["E1", "E2", "E3"]
    assert [e["source_url"] for e in result["evidence"]] == urls


@pytest.mark.asyncio
async def test_order_and_evidence_ids_preserved_regardless_of_completion_speed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if URL 3 finishes before URL 1, evidence IDs and order must reflect original ranking."""
    urls = [
        "https://example.com/slow1",
        "https://example.com/medium2",
        "https://example.com/fast3",
    ]

    # Delays inverted: fast finishes first, slow finishes last
    delays = {
        "https://example.com/slow1": 0.08,
        "https://example.com/medium2": 0.04,
        "https://example.com/fast3": 0.01,
    }

    agent = TrackingEvidenceAgent(delays=delays)
    fetcher = TrackingFetcher(delays=delays)

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 3)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    assert len(result["evidence"]) == 3
    # IDs and URLs MUST match original search order, NOT completion order!
    assert result["evidence"][0]["source_url"] == "https://example.com/slow1"
    assert result["evidence"][0]["evidence_id"] == "E1"
    assert result["evidence"][1]["source_url"] == "https://example.com/medium2"
    assert result["evidence"][1]["evidence_id"] == "E2"
    assert result["evidence"][2]["source_url"] == "https://example.com/fast3"
    assert result["evidence"][2]["evidence_id"] == "E3"


@pytest.mark.asyncio
async def test_single_fetch_failure_does_not_cancel_successful_extractions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A network fetch failure on one source must not prevent other sources from completing."""
    urls = [
        "https://example.com/ok1",
        "https://example.com/fail-http2",
        "https://example.com/ok3",
    ]

    agent = TrackingEvidenceAgent()
    fetcher = TrackingFetcher()

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 2)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    # ok1 and ok3 should succeed
    assert len(result["evidence"]) == 2
    assert [e["source_url"] for e in result["evidence"]] == [
        "https://example.com/ok1",
        "https://example.com/ok3",
    ]
    assert [e["evidence_id"] for e in result["evidence"]] == ["E1", "E2"]

    # fail-http2 should be recorded in source_failures
    assert len(result["source_failures"]) == 1
    assert result["source_failures"][0]["url"] == "https://example.com/fail-http2"
    assert result["source_failures"][0]["stage"] == "fetch"


@pytest.mark.asyncio
async def test_single_extraction_failure_does_not_cancel_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An extraction error on one source must not prevent other sources from completing."""
    urls = [
        "https://example.com/ok1",
        "https://example.com/fail-llm2",
        "https://example.com/ok3",
    ]

    agent = TrackingEvidenceAgent()
    fetcher = TrackingFetcher()

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 2)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    assert len(result["evidence"]) == 2
    assert len(result["source_failures"]) == 1
    assert result["source_failures"][0]["url"] == "https://example.com/fail-llm2"
    assert result["source_failures"][0]["stage"] == "extract"


@pytest.mark.asyncio
async def test_zero_relevance_filtering_preserved_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zero relevance evidence is discarded even in concurrent mode."""
    urls = [
        "https://example.com/zero-rel1",
        "https://example.com/ok2",
    ]

    agent = TrackingEvidenceAgent()
    fetcher = TrackingFetcher()

    monkeypatch.setattr(nodes, "create_research_agent", lambda: StaticResearcher(urls))
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda **kwargs: fetcher)
    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: agent)
    monkeypatch.setattr(nodes.settings, "evidence_max_concurrency", 2)

    state = _create_test_state(["Subquestion 1"])
    result = await nodes.research_node(state)

    assert len(result["evidence"]) == 1
    assert result["evidence"][0]["source_url"] == "https://example.com/ok2"
    assert result["evidence"][0]["evidence_id"] == "E1"
