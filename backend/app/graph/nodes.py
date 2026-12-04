import asyncio
import logging

import httpx

from app.agents.conflict import ConflictAgent
from app.agents.evidence import EvidenceAgent
from app.agents.planner import PlannerAgent
from app.agents.researcher import ResearchAgent
from app.agents.synthesis import SynthesisAgent
from app.core.config import settings
from app.core.error_sanitize import sanitize_error_message
from app.core.research_status import (
    DEGRADATION_CONFLICT_DETECTION,
    FAILURE_INSUFFICIENT_EVIDENCE,
    FAILURE_PLANNING_ERROR,
    FAILURE_SEARCH_ERROR,
    FAILURE_SYNTHESIS_ERROR,
    STAGE_SYNTHESIS,
    STATUS_COMPLETED,
    STATUS_PLANNING,
    STATUS_RESEARCHING,
    STATUS_SYNTHESIS_FAILED,
)
from app.graph.state import ResearchState
from app.llm.factory import (
    create_evidence_llm_client,
    create_fallback_llm_client,
    create_primary_llm_client,
)
from app.llm.resilient import ResilientLLMClient
from app.tools.citations import (
    build_citations,
    map_findings_to_citations,
)
from app.tools.content_cleaner import clean_and_budget_content
from app.tools.evidence_ranking import calculate_evidence_score, rank_evidence
from app.tools.factory import create_search_tool
from app.tools.fetch import SourceFetcher
from app.tools.follow_up import generate_follow_up_question
from app.tools.http_fetcher import HttpSourceFetcher
from app.tools.report_formatter import format_report_with_citations
from app.tools.research_router import decide_research_route
from app.tools.research_sufficiency import (
    evaluate_research_sufficiency,
)
from app.tools.source_failures import classify_source_failure
from app.tools.source_quality import assess_source_quality
from app.tools.url_utils import deduplicate_search_results

logger = logging.getLogger(__name__)


async def planner_node(state: ResearchState) -> ResearchState:
    """Generate a research plan using the planner agent."""

    logger.info(
        "planner_node_started",
        extra={"research_id": str(state.get("research_id"))},
    )

    planner = create_planner_agent()

    try:
        plan = await planner.create_plan(state["question"])
    except Exception as exc:  # noqa: BLE001
        sanitized_error = sanitize_error_message(str(exc))
        logger.error(
            "planner_node_failed",
            extra={
                "research_id": str(state.get("research_id")),
                "error": sanitized_error,
            },
        )
        return {
            **state,
            "status": STATUS_SYNTHESIS_FAILED,
            "failure_reason": FAILURE_PLANNING_ERROR,
            "error": f"Failed to generate research plan: {sanitized_error}",
            "research_plan": {
                "goal": state["question"],
                "subquestions": [],
            },
            "current_subquestion": None,
            "completed_subquestions": [],
            "research_iterations": 0,
            "max_research_iterations": 3,
        }

    logger.info(
        "planner_node_completed",
        extra={
            "research_id": str(state.get("research_id")),
            "subquestions_count": len(plan.subquestions),
        },
    )

    return {
        **state,
        "status": STATUS_PLANNING,
        "research_plan": {
            "goal": plan.goal,
            "subquestions": plan.subquestions,
        },
        "current_subquestion": None,
        "completed_subquestions": [],
        "research_iterations": 0,
        "max_research_iterations": 3,
    }



def create_planner_agent() -> PlannerAgent:
    """Create the configured planner agent."""

    llm_client = ResilientLLMClient(
        primary=create_primary_llm_client(),
        fallback=create_fallback_llm_client(),
    )

    return PlannerAgent(llm_client)


def follow_up_node(state: ResearchState) -> ResearchState:
    """Generate and store an adaptive follow-up research question."""

    subquestions = state["research_plan"]["subquestions"]

    sufficiency = evaluate_research_sufficiency(
        evidence=state["evidence"],
        source_failures=state["source_failures"],
        expected_subquestions=len(subquestions),
        conflicts=len(state["conflicts"]),
    )

    follow_up = generate_follow_up_question(
        original_question=state["question"],
        existing_subquestions=[
            *subquestions,
            *state["follow_up_subquestions"],
        ],
        sufficiency_reasons=list(sufficiency.reasons),
        conflict_topics=[
            conflict["topic"]
            for conflict in state["conflicts"]
        ],
    )

    if follow_up is None:
        return {
            **state,
            "current_subquestion": None,
        }

    return {
        **state,
        "follow_up_subquestions": [
            *state["follow_up_subquestions"],
            follow_up.question,
        ],
        "current_subquestion": None,
        "status": STATUS_RESEARCHING,
    }


def select_subquestion_node(state: ResearchState) -> ResearchState:
    """Select the next unanswered research subquestion."""

    if state.get("status") == STATUS_SYNTHESIS_FAILED:
        return state

    subquestions = state["research_plan"]["subquestions"]

    remaining_planned = [
        subquestion
        for subquestion in subquestions
        if subquestion not in state["completed_subquestions"]
    ]

    if remaining_planned:
        return {
            **state,
            "current_subquestion": remaining_planned[0],
            "status": STATUS_RESEARCHING,
        }

    remaining_follow_ups = [
        subquestion
        for subquestion in state["follow_up_subquestions"]
        if subquestion not in state["completed_subquestions"]
    ]

    if remaining_follow_ups:
        return {
            **state,
            "current_subquestion": remaining_follow_ups[0],
            "status": STATUS_RESEARCHING,
        }

    return {
        **state,
        "current_subquestion": None,
    }


def create_evidence_agent() -> EvidenceAgent:
    """Create the configured evidence extraction agent."""

    llm_client = ResilientLLMClient(
        primary=create_evidence_llm_client(),
        fallback=create_fallback_llm_client(),
    )

    return EvidenceAgent(llm_client)


def create_synthesis_agent() -> SynthesisAgent:
    """Create the configured synthesis agent."""

    llm_client = ResilientLLMClient(
        primary=create_primary_llm_client(),
        fallback=create_fallback_llm_client(),
    )

    return SynthesisAgent(llm_client)


def create_conflict_agent() -> ConflictAgent:
    """Create the configured conflict detection agent."""

    llm_client = ResilientLLMClient(
        primary=create_primary_llm_client(),
        fallback=create_fallback_llm_client(),
    )

    return ConflictAgent(llm_client)


async def research_node(state: ResearchState) -> ResearchState:
    """Research the current subquestion and extract evidence."""

    if state.get("status") == STATUS_SYNTHESIS_FAILED:
        return state

    current = state["current_subquestion"]

    if current is None:
        return {
            **state,
            "status": STATUS_RESEARCHING,
        }

    research_iterations = state["research_iterations"] + 1

    researcher = create_research_agent()
    fetcher = HttpSourceFetcher()
    evidence_agent = create_evidence_agent()

    sources = []

    if state["retry_urls"]:
        logger.info(
            "research_retry_started",
            extra={
                "research_id": str(state.get("research_id")),
                "retry_urls_count": len(state["retry_urls"]),
                "iteration": research_iterations,
            },
        )
        results = [
            {
                "title": "Retry source",
                "url": url,
                "snippet": "",
            }
            for url in state["retry_urls"]
        ]
    else:
        logger.info(
            "research_subquestion_started",
            extra={
                "research_id": str(state.get("research_id")),
                "subquestion": current,
                "iteration": research_iterations,
            },
        )
        try:
            results = await researcher.research(
                current,
                max_results=5,
            )
            results = deduplicate_search_results(results)
        except Exception as exc:  # noqa: BLE001
            sanitized_error = sanitize_error_message(str(exc))
            logger.error(
                "research_search_failed",
                extra={
                    "research_id": str(state.get("research_id")),
                    "subquestion": current,
                    "error": sanitized_error,
                },
            )
            return {
                **state,
                "status": STATUS_SYNTHESIS_FAILED,
                "current_subquestion": None,
                "failure_reason": FAILURE_SEARCH_ERROR,
                "error": f"Search service failed for '{current}': {sanitized_error}",
            }


    for result in results:
        quality = assess_source_quality(result["url"])

        if not state["retry_urls"]:
            sources.append(
                {
                    "title": result["title"],
                    "url": result["url"],
                    "publisher": None,
                    "published_at": None,
                    "quality_score": quality.score,
                    "quality_category": quality.category,
                    "quality_reasons": list(quality.reasons),
                }
            )

    evidence = []
    source_failures = []
    successful_retry_urls = set()

    concurrency_limit = max(1, settings.evidence_max_concurrency)
    semaphore = asyncio.Semaphore(concurrency_limit)

    async def _process_single_source(
        idx: int,
        result: dict,
        source_fetcher: SourceFetcher,
    ) -> dict:
        async with semaphore:
            url = result["url"]
            try:
                content = await source_fetcher.fetch(url)
            except httpx.HTTPError as exc:
                error_type, error_message, retryable = (
                    classify_source_failure("fetch", exc)
                )
                logger.warning(
                    "Failed to fetch source %s: %s",
                    url,
                    error_message,
                )
                return {
                    "index": idx,
                    "url": url,
                    "failure": {
                        "url": url,
                        "stage": "fetch",
                        "error_type": error_type,
                        "error_message": error_message,
                        "retryable": retryable,
                    },
                    "extracted": None,
                }

            prepared = clean_and_budget_content(
                content=content,
                max_chars=settings.evidence_max_input_chars,
            )

            logger.info(
                "evidence_content_prepared",
                extra={
                    "research_id": str(state.get("research_id")),
                    "url": url,
                    "original_content_chars": prepared.original_chars,
                    "cleaned_content_chars": prepared.cleaned_chars,
                    "final_content_chars": prepared.final_chars,
                    "truncated": prepared.truncated,
                },
            )

            try:
                extracted = await evidence_agent.extract(
                    subquestion=current,
                    source_url=url,
                    content=prepared.text,
                )
                return {
                    "index": idx,
                    "url": url,
                    "failure": None,
                    "extracted": extracted,
                }
            except RuntimeError as exc:
                error_type, error_message, retryable = (
                    classify_source_failure("extract", exc)
                )
                logger.warning(
                    "Failed to extract evidence from %s: %s",
                    url,
                    error_message,
                )
                return {
                    "index": idx,
                    "url": url,
                    "failure": {
                        "url": url,
                        "stage": "extract",
                        "error_type": error_type,
                        "error_message": error_message,
                        "retryable": retryable,
                    },
                    "extracted": None,
                }

    tasks = [
        _process_single_source(idx, r, fetcher)
        for idx, r in enumerate(results)
    ]
    processed_items = await asyncio.gather(*tasks, return_exceptions=True)

    valid_items = []
    for item in processed_items:
        if isinstance(item, dict):
            valid_items.append(item)
        elif isinstance(item, Exception):
            logger.error("Unexpected error in concurrent evidence extraction: %s", item)

    valid_items.sort(key=lambda x: x["index"])

    for item in valid_items:
        url = item["url"]
        failure = item["failure"]
        extracted = item["extracted"]

        if failure is not None:
            source_failures.append(failure)
            continue

        if url in state["retry_urls"]:
            successful_retry_urls.add(url)

        if extracted.relevance <= 0.0:
            logger.info(
                "evidence_discarded_zero_relevance",
                extra={
                    "research_id": str(state.get("research_id")),
                    "url": url,
                    "relevance": extracted.relevance,
                },
            )
            continue

        source_quality = assess_source_quality(url)

        evidence_score = calculate_evidence_score(
            relevance=extracted.relevance,
            confidence=extracted.confidence,
            source_quality=source_quality.score,
        )

        evidence.append(
            {
                "evidence_id": f"E{len(state['evidence']) + len(evidence) + 1}",
                "subquestion": current,
                "claim": extracted.claim,
                "supporting_text": extracted.supporting_text,
                "source_url": url,
                "relevance": extracted.relevance,
                "confidence": extracted.confidence,
                "evidence_score": evidence_score,
            }
        )

    completed = list(state["completed_subquestions"])

    if current not in completed:
        completed.append(current)

    all_evidence = [
        *state["evidence"],
        *evidence,
    ]

    if state["retry_urls"]:
        all_source_failures = list(state["source_failures"])
    else:
        all_source_failures = [
            *state["source_failures"],
            *source_failures,
        ]

    if research_iterations >= state["max_research_iterations"]:
        remaining_retry_urls = []
    else:
        remaining_retry_urls = [
            url
            for url in state["retry_urls"]
            if url not in successful_retry_urls
        ]

        remaining_retry_urls.extend(
            failure["url"]
            for failure in source_failures
            if failure["retryable"]
            and failure["url"] not in remaining_retry_urls
        )

    return {
        **state,
        "status": STATUS_RESEARCHING,
        "completed_subquestions": completed,
        "research_iterations": research_iterations,
        "sources": [
            *state["sources"],
            *sources,
        ],
        "source_failures": all_source_failures,
        "retry_urls": remaining_retry_urls,
        "evidence": rank_evidence(all_evidence),
    }


def route_after_research(state: ResearchState) -> str:
    """Decide whether research should continue or synthesis should begin."""

    if state.get("status") == STATUS_SYNTHESIS_FAILED:
        return "synthesis"

    if (
        state["retry_urls"]
        and state["research_iterations"] < state["max_research_iterations"]
    ):
        return "retry"

    subquestions = state["research_plan"]["subquestions"]

    remaining = [
        subquestion
        for subquestion in subquestions
        if subquestion not in state["completed_subquestions"]
    ]

    sufficiency = evaluate_research_sufficiency(
        evidence=state["evidence"],
        source_failures=state["source_failures"],
        expected_subquestions=len(subquestions),
        conflicts=len(state["conflicts"]),
    )

    decision = decide_research_route(
        sufficient=sufficiency.sufficient,
        completed_subquestions=len(
            state["completed_subquestions"]
        ),
        total_subquestions=len(subquestions),
        research_iterations=state["research_iterations"],
        max_research_iterations=state["max_research_iterations"],
        follow_up_questions=len(
            state["follow_up_subquestions"]
        ),
    )

    logger.info(
        "research_routing_decision",
        extra={
            "research_id": str(state.get("research_id")),
            "route": decision.route,
            "reason": decision.reason,
            "research_iterations": state["research_iterations"],
        },
    )


    if decision.route == "synthesis":
        return "synthesis"

    if remaining:
        return "select_subquestion"

    return "follow_up"


async def synthesis_node(state: ResearchState) -> ResearchState:
    """Detect conflicts, synthesize findings, and build citations."""

    if state.get("status") == STATUS_SYNTHESIS_FAILED:
        return state

    if len(state["evidence"]) < 2:
        sufficiency = evaluate_research_sufficiency(
            evidence=state["evidence"],
            source_failures=state["source_failures"],
            expected_subquestions=len(
                state["research_plan"]["subquestions"]
            ),
            conflicts=0,
        )

        citations = build_citations(state["evidence"])

        return {
            **state,
            "status": STATUS_SYNTHESIS_FAILED,
            "current_subquestion": None,
            "draft_report": None,
            "final_report": None,
            "citations": citations,
            "finding_citations": [],
            "conflicts": [],
            "sufficiency_score": sufficiency.score,
            "sufficiency_reasons": list(sufficiency.reasons),
            "error": "Insufficient evidence collected for synthesis.",
            "failure_reason": FAILURE_INSUFFICIENT_EVIDENCE,
            "degradations": list(state.get("degradations") or []),
        }

    conflict_agent = create_conflict_agent()

    conflicts = []
    conflict_degradations: list[dict] = []

    subquestions = state["research_plan"]["subquestions"]

    for subquestion in subquestions:
        subquestion_evidence = [
            item
            for item in state["evidence"]
            if item["subquestion"] == subquestion
        ]

        if len(subquestion_evidence) < 2:
            continue

        try:
            detected = await conflict_agent.detect(
                subquestion=subquestion,
                evidence=subquestion_evidence,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "conflict_detection_failed",
                extra={
                    "research_id": str(state.get("research_id")),
                    "subquestion": subquestion,
                    "error": sanitize_error_message(str(exc)),
                },
            )
            detected = []
            conflict_degradations.append(
                {
                    "stage": STAGE_SYNTHESIS,
                    "reason": DEGRADATION_CONFLICT_DETECTION,
                    "detail": subquestion,
                }
            )

        conflicts.extend(
            {
                "topic": conflict.topic,
                "claims": [
                    conflict.evidence_a,
                    conflict.evidence_b,
                ],
                "explanation": conflict.explanation,
                "conflict_type": conflict.conflict_type,
                "severity": conflict.severity,
                "confidence": conflict.confidence,
            }
            for conflict in detected
        )

    sufficiency = evaluate_research_sufficiency(
        evidence=state["evidence"],
        source_failures=state["source_failures"],
        expected_subquestions=len(
            state["research_plan"]["subquestions"]
        ),
        conflicts=len(conflicts),
    )
    citations = build_citations(state["evidence"])

    synthesis_agent = create_synthesis_agent()

    try:
        result = await synthesis_agent.synthesize(
            question=state["question"],
            evidence=state["evidence"],
            conflicts=conflicts,
        )
    except (RuntimeError, ValueError) as exc:
        logger.warning(
            "synthesis_generation_failed",
            extra={
                "research_id": str(state.get("research_id")),
                "error": sanitize_error_message(str(exc)),
            },
        )

        return {

            **state,
            "status": STATUS_SYNTHESIS_FAILED,
            "current_subquestion": None,
            "draft_report": None,
            "final_report": None,
            "confidence": None,
            "conflicts": conflicts,
            "citations": citations,
            "sufficiency_score": sufficiency.score,
            "sufficiency_reasons": list(sufficiency.reasons),
            "error": sanitize_error_message(str(exc)),
            "failure_reason": FAILURE_SYNTHESIS_ERROR,
            "degradations": [
                *(state.get("degradations") or []),
                *conflict_degradations,
            ],
        }

    finding_citations = map_findings_to_citations(
        [
            finding.model_dump()
            for finding in result.key_findings
        ],
        state["evidence"],
        citations,
    )

    logger.info(
        "synthesis_node_completed",
        extra={
            "research_id": str(state.get("research_id")),
            "confidence": result.confidence,
        },
    )

    return {
        **state,
        "status": STATUS_COMPLETED,

        "current_subquestion": None,
        "draft_report": result.executive_summary,
        "final_report": format_report_with_citations(
            result.executive_summary,
            citations,
            finding_citations,
            [
                finding.claim
                for finding in result.key_findings
            ],
        ),
        "conflicts": conflicts,
        "citations": citations,
        "finding_citations": finding_citations,
        "sufficiency_score": sufficiency.score,
        "sufficiency_reasons": list(sufficiency.reasons),
        "confidence": result.confidence,
        "error": None,
        "failure_reason": None,
        "degradations": [
            *(state.get("degradations") or []),
            *conflict_degradations,
        ],
    }


def create_research_agent() -> ResearchAgent:
    """Create the configured research agent."""

    return ResearchAgent(create_search_tool())
