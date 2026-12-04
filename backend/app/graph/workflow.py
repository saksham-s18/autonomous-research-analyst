"""LangGraph research workflow."""

from langgraph.graph import END, START, StateGraph

from app.core.research_status import STATUS_SYNTHESIS_FAILED
from app.graph.nodes import (
    follow_up_node,
    planner_node,
    research_node,
    route_after_research,
    select_subquestion_node,
    synthesis_node,
)
from app.graph.state import ResearchState


def route_workflow_entry(state: ResearchState) -> str:
    """Route new research to planning and resumed research to progress."""
    if state["completed_subquestions"]:
        return "select_subquestion"

    return "planner"


def route_after_planner(state: ResearchState) -> str:
    """Route failed planning directly to synthesis for terminal exit."""
    if state.get("status") == STATUS_SYNTHESIS_FAILED:
        return "synthesis"

    return "select_subquestion"


def build_research_graph():
    """Build the research workflow graph."""

    graph = StateGraph(ResearchState)

    graph.add_node("planner", planner_node)
    graph.add_node("select_subquestion", select_subquestion_node)
    graph.add_node("research", research_node)
    graph.add_node("follow_up", follow_up_node)
    graph.add_node("synthesis", synthesis_node)

    graph.add_conditional_edges(
        START,
        route_workflow_entry,
        {
            "planner": "planner",
            "select_subquestion": "select_subquestion",
        },
    )
    graph.add_conditional_edges(
        "planner",
        route_after_planner,
        {
            "select_subquestion": "select_subquestion",
            "synthesis": "synthesis",
        },
    )
    graph.add_edge("select_subquestion", "research")

    graph.add_conditional_edges(
    "research",
    route_after_research,
        {
            "select_subquestion": "select_subquestion",
            "follow_up": "follow_up",
            "synthesis": "synthesis",
            "retry": "research",
        }
    )

    graph.add_edge("follow_up", "select_subquestion")
    graph.add_edge("synthesis", END)

    return graph.compile()