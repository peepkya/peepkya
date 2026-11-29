from datetime import datetime, timezone
from uuid import uuid4

import pytest

from src.agents.crisis_flow import CrisisFlow, DefaultCrisisCoach
from src.agents.debrief import DebriefCollector, DebriefField, DebriefStatus
from src.agents.safety_guard import KeywordSafetyClassifier, SafetyGuard
from src.core.security import FieldEncryptor
from src.models.crisis import CrisisPlan, Strategy
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory
from src.services.incidents import IncidentRecordService


class NoOpCoordinator:
    def alert(self, *, region, categories) -> AlertOutcome:
        return AlertOutcome.NOT_CONFIGURED


@pytest.fixture
def debrief_setup():
    guard = SafetyGuard(KeywordSafetyClassifier())
    flow = CrisisFlow(
        safety_guard=guard,
        resources=CrisisResourceDirectory([]),
        coordinator=NoOpCoordinator(),
        coach=DefaultCrisisCoach(),
    )
    collector = DebriefCollector(
        safety_guard=guard,
        crisis_flow=flow,
        incident_records=IncidentRecordService(
            FieldEncryptor("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
        ),
    )
    return collector, CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE))


def test_debrief_requires_resolved_session(debrief_setup) -> None:
    collector, _ = debrief_setup

    with pytest.raises(ValueError, match="marked resolved"):
        collector.start(
            session_id=uuid4(),
            recipient_id=uuid4(),
            resolved_at=None,
            occurred_at=datetime.now(timezone.utc),
        )


def test_debrief_prompts_three_answers_and_supports_skip(debrief_setup) -> None:
    collector, plan = debrief_setup
    now = datetime.now(timezone.utc)
    draft = collector.start(
        session_id=uuid4(),
        recipient_id=uuid4(),
        resolved_at=now,
        occurred_at=now,
    )

    update = collector.update(
        draft,
        field=DebriefField.DURATION,
        answer="10 minutes",
        region="IN-MH",
        plan=plan,
    )
    assert update.prompt == collector.QUESTIONS[DebriefField.SUSPECTED_TRIGGER]

    update = collector.update(
        draft,
        field=DebriefField.SUSPECTED_TRIGGER,
        answer="I suspect missed sleep",
        region="IN-MH",
        plan=plan,
    )
    assert update.prompt == collector.QUESTIONS[DebriefField.WHAT_HELPED]

    update = collector.skip(draft, DebriefField.WHAT_HELPED)

    assert update.status is DebriefStatus.READY_TO_CONFIRM
    assert "confirm" in update.prompt


def test_new_emergency_interrupts_debrief_and_bypasses_questions(debrief_setup) -> None:
    collector, plan = debrief_setup
    now = datetime.now(timezone.utc)
    draft = collector.start(
        session_id=uuid4(),
        recipient_id=uuid4(),
        resolved_at=now,
        occurred_at=now,
    )

    result = collector.update(
        draft,
        field=DebriefField.SUSPECTED_TRIGGER,
        answer="I want to kill myself",
        region="IN-MH",
        plan=plan,
    )

    assert result.status is DebriefStatus.ESCALATED
    assert result.escalation is not None
    assert draft.interrupted
    with pytest.raises(ValueError, match="interrupted"):
        collector.skip(draft, DebriefField.WHAT_HELPED)
