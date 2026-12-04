"""M4 workflow reliability: failure classification, degradation and guards."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.research_status import (
    DEGRADATION_CONFLICT_DETECTION,
    FAILURE_INSUFFICIENT_EVIDENCE,
    FAILURE_INTERNAL_ERROR,
    FAILURE_PLANNING_ERROR,
    FAILURE_SEARCH_ERROR,
    FAILURE_SYNTHESIS_ERROR,
    FAILURE_TIMEOUT,
    STAGE_SYNTHESIS,
    STATUS_COMPLETED,
    STATUS_PENDING,
    STATUS_RESEARCHING,
    STATUS_SYNTHESIS_FAILED,
)
from app.graph import nodes
from app.graph.state import create_initial_research_state
from app.models.research_session import ResearchSession
from app.repositories.research_session import ResearchSessionRepository
from app.services.research import ResearchService

OWNER_ID = uuid4()


class _FakeConflictAgent:
    async def detect(self, subquestion: str, evidence: list) -> list:
        return []


class _FailingConflictAgent:
    async def detect(self, subquestion: str, evidence: list) -> list:
        raise RuntimeError("conflict provider timed out")


class _FakeSynthesisAgent:
    async def synthesize(self, question: str, evidence: list, conflicts: list):
        from app.agents.synthesis import SynthesisOutput

        return SynthesisOutput(
            title="Report",
            executive_summary="Summary.",
            key_findings=[
                {"claim": "A claim.", "evidence_ids": ["E1"]},
            ],
            detailed_analysis="Analysis.",
            conflicting_evidence=[],
            limitations=[],
            conclusion="Conclusion.",
            confidence=0.8,
        )


def _evidence(subquestion: str) -> list[dict]:
    return [
        {
            "evidence_id": "E1",
            "subquestion": subquestion,
            "claim": "First claim.",
            "supporting_text": "First support.",
            "source_url": "https://example.com/a",
            "relevance": 0.9,
            "confidence": 0.9,
            "evidence_score": 0.9,
        },
        {
            "evidence_id": "E2",
            "subquestion": subquestion,
            "claim": "Second claim.",
            "supporting_text": "Second support.",
            "source_url": "https://example.com/b",
            "relevance": 0.8,
            "confidence": 0.8,
            "evidence_score": 0.8,
        },
    ]


def _state_with_evidence() -> dict:
    subquestion = "What are the employment effects?"
    state = create_initial_research_state(
        uuid4(),
        "What are the effects of AI automation?",
    )
    state["status"] = STATUS_RESEARCHING
    state["research_plan"] = {
        "goal": "What are the effects of AI automation?",
        "subquestions": [subquestion],
    }
    state["completed_subquestions"] = [subquestion]
    state["evidence"] = _evidence(subquestion)

    return state


@pytest.mark.asyncio
async def test_planner_failure_records_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingPlanner:
        async def create_plan(self, question: str):
            raise RuntimeError("Primary and fallback LLM failed")

    monkeypatch.setattr(nodes, "create_planner_agent", lambda: _FailingPlanner())

    result = await nodes.planner_node(
        create_initial_research_state(uuid4(), "Question?"),
    )

    assert result["status"] == STATUS_SYNTHESIS_FAILED
    assert result["failure_reason"] == FAILURE_PLANNING_ERROR
    assert "Failed to generate research plan" in result["error"]


@pytest.mark.asyncio
async def test_planner_failure_redacts_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-live-PLANNER-SECRET"

    class _FailingPlanner:
        async def create_plan(self, question: str):
            raise RuntimeError(f"auth failed with Bearer {secret}")

    monkeypatch.setattr(nodes, "create_planner_agent", lambda: _FailingPlanner())

    result = await nodes.planner_node(
        create_initial_research_state(uuid4(), "Question?"),
    )

    assert secret not in result["error"]
    assert "[REDACTED]" in result["error"]


@pytest.mark.asyncio
async def test_search_failure_records_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingResearchAgent:
        async def research(self, subquestion: str, max_results: int = 5):
            raise RuntimeError("Tavily quota exhausted")

    monkeypatch.setattr(
        nodes,
        "create_research_agent",
        lambda: _FailingResearchAgent(),
    )

    state = create_initial_research_state(uuid4(), "Question?")
    state["status"] = STATUS_RESEARCHING
    state["research_plan"] = {
        "goal": "Question?",
        "subquestions": ["How does it work?"],
    }
    state["current_subquestion"] = "How does it work?"

    result = await nodes.research_node(state)

    assert result["status"] == STATUS_SYNTHESIS_FAILED
    assert result["failure_reason"] == FAILURE_SEARCH_ERROR
    assert result["current_subquestion"] is None


@pytest.mark.asyncio
async def test_insufficient_evidence_records_reason() -> None:
    state = create_initial_research_state(uuid4(), "Question?")
    state["status"] = STATUS_RESEARCHING

    result = await nodes.synthesis_node(state)

    assert result["status"] == STATUS_SYNTHESIS_FAILED
    assert result["failure_reason"] == FAILURE_INSUFFICIENT_EVIDENCE
    assert result["degradations"] == []


@pytest.mark.asyncio
async def test_insufficient_evidence_preserves_degradations() -> None:
    state = create_initial_research_state(uuid4(), "Question?")
    state["status"] = STATUS_RESEARCHING
    state["degradations"] = [
        {
            "stage": STAGE_SYNTHESIS,
            "reason": DEGRADATION_CONFLICT_DETECTION,
            "detail": "Earlier failure.",
        }
    ]

    result = await nodes.synthesis_node(state)

    assert result["degradations"] == state["degradations"]


@pytest.mark.asyncio
async def test_synthesis_exception_records_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingSynthesisAgent:
        async def synthesize(self, question: str, evidence: list, conflicts: list):
            raise RuntimeError("provider returned invalid JSON")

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

    assert result["status"] == STATUS_SYNTHESIS_FAILED
    assert result["failure_reason"] == FAILURE_SYNTHESIS_ERROR
    assert result["error"] == "provider returned invalid JSON"
    assert result["conflicts"] == []


@pytest.mark.asyncio
async def test_clean_synthesis_reports_no_degradation(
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

    assert result["status"] == STATUS_COMPLETED
    assert result["degradations"] == []
    assert result["error"] is None
    assert result["failure_reason"] is None


@pytest.mark.asyncio
async def test_conflict_agent_failure_is_recorded_as_degradation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        nodes,
        "create_conflict_agent",
        lambda: _FailingConflictAgent(),
    )
    monkeypatch.setattr(
        nodes,
        "create_synthesis_agent",
        lambda: _FakeSynthesisAgent(),
    )

    result = await nodes.synthesis_node(_state_with_evidence())

    # The research still completes, but it is not a clean success.
    assert result["status"] == STATUS_COMPLETED
    assert result["degradations"] == [
        {
            "stage": STAGE_SYNTHESIS,
            "reason": DEGRADATION_CONFLICT_DETECTION,
            "detail": "What are the employment effects?",
        }
    ]


def _mock_repository() -> AsyncMock:
    return AsyncMock(spec=ResearchSessionRepository)


class _SlowGraph:
    async def astream(self, initial_state, stream_mode):
        yield {**initial_state, "status": STATUS_RESEARCHING}
        await asyncio.sleep(5)
        yield {**initial_state, "status": STATUS_COMPLETED}


class _EmptyGraph:
    async def astream(self, initial_state, stream_mode):
        if False:  # pragma: no cover - keeps this an async generator
            yield initial_state


@pytest.mark.asyncio
async def test_run_research_times_out_into_terminal_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_PENDING,
    )
    repository.get_workflow_session.return_value = research_session
    repository.claim_for_execution.return_value = research_session

    monkeypatch.setattr(
        "app.services.research.settings",
        SimpleNamespace(research_workflow_timeout_seconds=0.01),
    )
    monkeypatch.setattr(
        service,
        "_build_research_graph",
        lambda: _SlowGraph(),
    )

    await service.run_research(research_session.id)

    mark_failed_kwargs = repository.mark_failed.await_args.kwargs

    assert mark_failed_kwargs["failure_reason"] == FAILURE_TIMEOUT
    assert "timeout" in mark_failed_kwargs["error"]

    # Only the state completed before the deadline is checkpointed.
    assert repository.save_checkpoint.await_count == 1
    saved_state = repository.save_checkpoint.await_args_list[0].args[1]
    assert saved_state["status"] == STATUS_RESEARCHING

    repository.save_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_research_marks_none_result_as_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_PENDING,
    )
    repository.get_workflow_session.return_value = research_session
    repository.claim_for_execution.return_value = research_session

    monkeypatch.setattr(
        service,
        "_build_research_graph",
        lambda: _EmptyGraph(),
    )

    await service.run_research(research_session.id)

    repository.mark_failed.assert_awaited_once()
    assert (
        repository.mark_failed.await_args.kwargs["failure_reason"]
        == FAILURE_INTERNAL_ERROR
    )
    repository.save_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_research_skips_completed_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_COMPLETED,
    )
    repository.get_workflow_session.return_value = research_session

    def _fail():
        raise AssertionError("A terminal session must not be re-executed.")

    monkeypatch.setattr(service, "_build_research_graph", _fail)

    result = await service.run_research(research_session.id)

    assert result is research_session
    repository.claim_for_execution.assert_not_awaited()
    repository.save_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_research_skips_failed_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_SYNTHESIS_FAILED,
    )
    repository.get_workflow_session.return_value = research_session

    def _fail():
        raise AssertionError("A terminal session must not be re-executed.")

    monkeypatch.setattr(service, "_build_research_graph", _fail)

    result = await service.run_research(research_session.id)

    assert result is research_session
    repository.claim_for_execution.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_research_skips_when_claim_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A concurrent runner that already claimed the session wins."""

    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_PENDING,
    )
    repository.get_workflow_session.side_effect = [
        research_session,
        research_session,
    ]
    repository.claim_for_execution.return_value = None

    def _fail():
        raise AssertionError("The graph must not run without a claim.")

    monkeypatch.setattr(service, "_build_research_graph", _fail)

    result = await service.run_research(research_session.id)

    assert result is research_session
    repository.claim_for_execution.assert_awaited_once()
    repository.save_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_research_persists_failure_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_PENDING,
    )
    repository.get_workflow_session.return_value = research_session
    repository.claim_for_execution.return_value = research_session

    degradations = [
        {
            "stage": STAGE_SYNTHESIS,
            "reason": DEGRADATION_CONFLICT_DETECTION,
            "detail": "What are the employment effects?",
        }
    ]
    failed_state = {
        "status": STATUS_SYNTHESIS_FAILED,
        "research_plan": {"goal": "Question?", "subquestions": []},
        "sources": [],
        "evidence": [],
        "citations": [],
        "conflicts": [],
        "sufficiency_score": 0.0,
        "sufficiency_reasons": [],
        "confidence": None,
        "final_report": None,
        "error": "Search service failed.",
        "failure_reason": FAILURE_SEARCH_ERROR,
        "degradations": degradations,
    }

    class _FailingGraph:
        async def astream(self, initial_state, stream_mode):
            yield failed_state

    monkeypatch.setattr(
        service,
        "_build_research_graph",
        lambda: _FailingGraph(),
    )

    await service.run_research(research_session.id)

    repository.save_result.assert_awaited_once()
    kwargs = repository.save_result.await_args.kwargs

    assert kwargs["status"] == STATUS_SYNTHESIS_FAILED
    assert kwargs["error"] == "Search service failed."
    assert kwargs["failure_reason"] == FAILURE_SEARCH_ERROR
    assert kwargs["degradations"] == degradations


@pytest.mark.asyncio
async def test_run_research_returns_session_when_missing() -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    repository.get_workflow_session.return_value = None

    result = await service.run_research(uuid4())

    assert result is None
    repository.claim_for_execution.assert_not_awaited()


@pytest.mark.asyncio
async def test_timeout_applies_to_resume_as_well(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _mock_repository()
    service = ResearchService(repository)

    research_session = ResearchSession(
        question="Question?",
        status=STATUS_RESEARCHING,
    )
    repository.get_by_id.return_value = research_session
    repository.get_checkpoint.return_value = {
        "status": STATUS_RESEARCHING,
        "completed_subquestions": ["done"],
        "research_plan": {"goal": "Question?", "subquestions": ["done"]},
    }

    monkeypatch.setattr(
        "app.services.research.settings",
        SimpleNamespace(research_workflow_timeout_seconds=0.01),
    )
    monkeypatch.setattr(
        service,
        "_build_research_graph",
        lambda: _SlowGraph(),
    )

    await service.resume_research(
        research_session.id,
        user_id=OWNER_ID,
    )

    assert (
        repository.mark_failed.await_args.kwargs["failure_reason"]
        == FAILURE_TIMEOUT
    )
