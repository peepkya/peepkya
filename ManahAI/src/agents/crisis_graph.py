from __future__ import annotations

from typing import Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, StateGraph

from src.agents.crisis_flow import CrisisFlow, CrisisResponse
from src.agents.safety_guard import AssessmentStatus, RiskCategory, SafetyGuard
from src.models.crisis import CrisisPlan


Route = Literal["escalate", "safe_check", "coach"]


class CrisisGraphState(TypedDict, total=False):
    session_id: str
    region: str
    assessment_status: str
    risk_categories: list[str]
    has_confirmed_plan: bool
    route: Route


def _route_node(state: CrisisGraphState) -> CrisisGraphState:
    status = state.get("assessment_status")
    if status == AssessmentStatus.DETECTED.value:
        return {"route": "escalate"}
    if status == AssessmentStatus.UNCERTAIN.value or not state.get("has_confirmed_plan"):
        return {"route": "safe_check"}
    return {"route": "coach"}


def build_crisis_graph(*, checkpointer=None):
    """Build routing graph whose persisted state never includes user message text."""
    graph = StateGraph(CrisisGraphState)
    graph.add_node("route", _route_node)
    graph.set_entry_point("route")
    graph.add_conditional_edges(
        "route",
        lambda state: state["route"],
        {
            "escalate": END,
            "safe_check": END,
            "coach": END,
        },
    )
    return graph.compile(checkpointer=checkpointer)


class CrisisGraph:
    def __init__(
        self,
        *,
        safety_guard: SafetyGuard,
        flow: CrisisFlow,
        checkpointer=None,
    ) -> None:
        self._safety_guard = safety_guard
        self._flow = flow
        self._graph = build_crisis_graph(checkpointer=checkpointer)

    def handle(
        self,
        message: str,
        *,
        session_id: UUID,
        region: str,
        plan: CrisisPlan | None,
    ) -> CrisisResponse:
        assessment = self._safety_guard.assess(message)
        input_state: CrisisGraphState = {
            "session_id": str(session_id),
            "region": region,
            "assessment_status": assessment.status.value,
            "risk_categories": [category.value for category in assessment.categories],
            "has_confirmed_plan": plan is not None,
        }
        config = {"configurable": {"thread_id": str(session_id)}}
        decision = self._graph.invoke(input_state, config=config)
        expected_route = _expected_route(assessment.status, plan)
        if decision.get("route") != expected_route:
            raise RuntimeError("Crisis graph returned an invalid safety route.")
        return self._flow.handle_assessment(
            assessment,
            region=region,
            plan=plan,
        )


def _expected_route(status: AssessmentStatus, plan: CrisisPlan | None) -> Route:
    if status is AssessmentStatus.DETECTED:
        return "escalate"
    if status is AssessmentStatus.UNCERTAIN or plan is None:
        return "safe_check"
    return "coach"
