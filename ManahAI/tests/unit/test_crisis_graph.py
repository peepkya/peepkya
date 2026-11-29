from datetime import date
from uuid import uuid4

from src.agents.crisis_flow import CrisisFlow, DefaultCrisisCoach, EscalationStatus
from src.agents.crisis_graph import CrisisGraph
from src.agents.safety_guard import KeywordSafetyClassifier, SafetyGuard
from src.models.crisis import CrisisPlan, Strategy, VerifiedHelpline
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory


class CountingCoordinator:
    def __init__(self) -> None:
        self.count = 0

    def alert(self, *, region, categories) -> AlertOutcome:
        self.count += 1
        return AlertOutcome.NOT_CONFIGURED


class CountingCoach(DefaultCrisisCoach):
    def __init__(self) -> None:
        self.count = 0

    def respond(self, plan):
        self.count += 1
        return super().respond(plan)


def _graph():
    guard = SafetyGuard(KeywordSafetyClassifier())
    coordinator = CountingCoordinator()
    coach = CountingCoach()
    flow = CrisisFlow(
        safety_guard=guard,
        resources=CrisisResourceDirectory(
            [
                VerifiedHelpline(
                    region="IN-MH",
                    name="Test line",
                    phone_number="+999000000001",
                    verified=True,
                    active=True,
                    verified_at=date(2026, 11, 27),
                )
            ]
        ),
        coordinator=coordinator,
        coach=coach,
    )
    return CrisisGraph(safety_guard=guard, flow=flow), coordinator, coach


def test_crisis_graph_escalates_before_coaching() -> None:
    graph, coordinator, coach = _graph()

    response = graph.handle(
        "I want to kill myself",
        session_id=uuid4(),
        region="IN-MH",
        plan=CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE)),
    )

    assert response.escalation_status is EscalationStatus.ALERT_NOT_CONFIGURED
    assert coordinator.count == 1
    assert coach.count == 0


def test_crisis_graph_only_uses_confirmed_plan_for_coaching() -> None:
    graph, coordinator, coach = _graph()

    response = graph.handle(
        "The room is quiet and we are sitting together safely",
        session_id=uuid4(),
        region="IN-MH",
        plan=CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE)),
    )

    assert len(response.steps) == 3
    assert coach.count == 1
    assert coordinator.count == 0


def test_crisis_graph_ambiguous_input_uses_safety_check_without_coach() -> None:
    graph, coordinator, coach = _graph()

    response = graph.handle(
        "help",
        session_id=uuid4(),
        region="IN-MH",
        plan=None,
    )

    assert "physically safe" in response.text
    assert coach.count == 0
    assert coordinator.count == 0
