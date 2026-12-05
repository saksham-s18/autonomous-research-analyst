"""Findings must survive from synthesis into the persisted result payload."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.agents.synthesis import ResearchFinding, SynthesisOutput
from app.graph import nodes
from app.graph.state import create_initial_research_state


class _FakeConflictAgent:
    async def detect(self, subquestion: str, evidence: list[dict]) -> list:
        return []


class _FakeSynthesisAgent:
    async def synthesize(
        self,
        question: str,
        evidence: list[dict],
        conflicts: list[dict],
    ) -> SynthesisOutput:
        return SynthesisOutput(
            title="AI automation and employment",
            executive_summary="AI automation changes demand for routine tasks.",
            key_findings=[
                ResearchFinding(
                    claim="AI automation changes demand for routine tasks.",
                    evidence_ids=["E1", "E2"],
                ),
                ResearchFinding(
                    claim="Effects differ by sector.",
                    evidence_ids=["E2"],
                ),
            ],
            detailed_analysis="Analysis of the evidence.",
            conflicting_evidence=[],
            limitations=["Limited sector coverage."],
            conclusion="Automation reshapes task demand.",
            confidence=0.82,
        )


def _state_with_evidence():
    state = create_initial_research_state(
        uuid4(),
        "What are the effects of AI automation?",
    )
    state["research_plan"] = {
        "goal": "What are the effects of AI automation?",
        "subquestions": ["What are the employment effects?"],
    }
    state["completed_subquestions"] = ["What are the employment effects?"]
    state["evidence"] = [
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
    return state


@pytest.mark.asyncio
async def test_synthesis_emits_findings_and_finding_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        nodes,
        "create_conflict_agent",
        lambda: _FakeConflictAgent(),
    )
    monkeypatch.setattr(
        nodes,
        "create_synthesis_agent",
        lambda: _FakeSynthesisAgent(),
    )

    result = await nodes.synthesis_node(_state_with_evidence())

    assert result["status"] == "completed"
    assert result["findings"] == [
        {
            "claim": "AI automation changes demand for routine tasks.",
            "evidence_ids": ["E1", "E2"],
        },
        {
            "claim": "Effects differ by sector.",
            "evidence_ids": ["E2"],
        },
    ]
    assert result["finding_citations"] == [[1, 2], [2]]
    assert result["citations"] == [
        {"citation_id": 1, "url": "https://example.com/a"},
        {"citation_id": 2, "url": "https://example.com/b"},
    ]


def test_synthesis_output_requires_at_least_one_finding() -> None:
    """A successful synthesis cannot express "no findings" by contract.

    Empty findings therefore reach persistence only through a result payload,
    which the repository and the API must still round-trip as ``[]`` rather
    than ``null``.
    """

    with pytest.raises(ValueError):
        SynthesisOutput(
            title="No findings",
            executive_summary="No claim met the synthesis bar.",
            key_findings=[],
            detailed_analysis="Analysis.",
            conflicting_evidence=[],
            limitations=[],
            conclusion="Conclusion.",
            confidence=0.5,
        )


@pytest.mark.asyncio
async def test_synthesis_failure_clears_findings_and_records_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingSynthesisAgent:
        async def synthesize(self, **kwargs) -> SynthesisOutput:
            raise ValueError("provider returned invalid JSON")

    monkeypatch.setattr(
        nodes,
        "create_conflict_agent",
        lambda: _FakeConflictAgent(),
    )
    monkeypatch.setattr(
        nodes,
        "create_synthesis_agent",
        lambda: _FailingSynthesisAgent(),
    )

    result = await nodes.synthesis_node(_state_with_evidence())

    assert result["status"] == "synthesis_failed"
    assert result["findings"] == []
    assert result["finding_citations"] == []
    assert result["failure_reason"] == "synthesis_error"
