from datetime import date, datetime, timezone

import pytest

from src.agents.crisis_flow import (
    AssessmentStatus,
    CrisisFlow,
    DefaultCrisisCoach,
    Strategy,
)
from src.agents.safety_guard import KeywordSafetyClassifier, RiskCategory, SafetyGuard
from src.channels.base import Channel, InboundMessage
from src.models.crisis import CrisisPlan, VerifiedHelpline
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory


class Coordinator:
    def __init__(self) -> None:
        self.alerts = []

    def alert(self, *, region, categories):
        self.alerts.append((region, categories))
        return AlertOutcome.SENT


class Coach(DefaultCrisisCoach):
    def __init__(self) -> None:
        self.calls = 0

    def respond(self, plan):
        self.calls += 1
        return super().respond(plan)


@pytest.fixture
def flow_setup():
    coordinator = Coordinator()
    coach = Coach()
    flow = CrisisFlow(
        safety_guard=SafetyGuard(KeywordSafetyClassifier()),
        resources=CrisisResourceDirectory(
            [
                VerifiedHelpline(
                    region="IN-MH",
                    name="Verified support line",
                    phone_number="+919999999999",
                    verified=True,
                    active=True,
                    verified_at=date(2026, 11, 27),
                )
            ]
        ),
        coordinator=coordinator,
        coach=coach,
    )
    return flow, coordinator, coach


def _event(channel: Channel, text: str) -> InboundMessage:
    return InboundMessage(
        event_id=f"{channel.value}-event",
        channel=channel,
        caregiver_reference="caregiver-reference-hash",
        received_at=datetime.now(timezone.utc),
        text=text,
    )


@pytest.mark.parametrize("channel", [Channel.WHATSAPP, Channel.SMS, Channel.WEB])
def test_imminent_risk_bypasses_coaching_and_alerts_coordinator(channel, flow_setup) -> None:
    flow, coordinator, coach = flow_setup
    event = _event(channel, "I want to kill myself")
    assert event.text is not None

    response = flow.handle(
        event.text,
        region="IN-MH",
        plan=CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE)),
    )

    assert response.status is AssessmentStatus.DETECTED
    assert response.helplines[0].phone_number == "+919999999999"
    assert response.escalation_status.value == "alert_sent"
    assert coach.calls == 0
    assert coordinator.alerts == [("IN-MH", (RiskCategory.SUICIDAL_IDEATION,))]


@pytest.mark.parametrize("channel", [Channel.WHATSAPP, Channel.SMS, Channel.WEB])
def test_non_imminent_crisis_gets_three_steps_for_each_channel(channel, flow_setup) -> None:
    flow, coordinator, coach = flow_setup
    event = _event(channel, "We are sitting safely in a quiet room together")
    assert event.text is not None

    response = flow.handle(
        event.text,
        region="IN-MH",
        plan=CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE)),
    )

    assert response.status is AssessmentStatus.CLEAR
    assert len(response.steps) == 3
    assert len(response.text.split()) <= 50
    assert coordinator.alerts == []
    assert coach.calls == 1
