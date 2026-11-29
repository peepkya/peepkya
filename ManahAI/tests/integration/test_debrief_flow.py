from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agents.crisis_flow import CrisisFlow, DefaultCrisisCoach
from src.agents.debrief import DebriefCollector, DebriefField
from src.agents.safety_guard import KeywordSafetyClassifier, SafetyGuard
from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.core.security import FieldEncryptor
from src.models.db import (
    CaregiverRecord,
    CareRecipientRecord,
    CrisisSessionRecord,
    IncidentRecord,
)
from src.models.crisis import CrisisPlan, Strategy
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory
from src.services.incidents import IncidentRecordService


class NoOpCoordinator:
    def alert(self, *, region, categories) -> AlertOutcome:
        return AlertOutcome.NOT_CONFIGURED


@pytest.fixture
def incident_encryptor() -> FieldEncryptor:
    return FieldEncryptor("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")


@pytest_asyncio.fixture
async def incident_session():
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    factory = build_session_factory(engine)
    async with factory() as session:
        caregiver_id = uuid4()
        recipient_id = uuid4()
        crisis_session_id = uuid4()
        session.add(
            CaregiverRecord(
                id=caregiver_id,
                phone_hash=f"hash-{caregiver_id}",
                encrypted_phone=b"encrypted-phone",
                region_code="IN-MH",
            )
        )
        session.add(
            CareRecipientRecord(
                id=recipient_id,
                caregiver_id=caregiver_id,
                encrypted_alias=b"encrypted-alias",
            )
        )
        session.add(
            CrisisSessionRecord(
                id=crisis_session_id,
                recipient_id=recipient_id,
                channel="web",
                status="resolved",
                started_at=datetime.now(timezone.utc) - timedelta(hours=3),
                resolved_at=datetime.now(timezone.utc) - timedelta(hours=2),
            )
        )
        await session.commit()
        yield session, recipient_id, crisis_session_id
    await engine.dispose()


@pytest.mark.asyncio
async def test_debrief_confirm_saves_only_confirmed_encrypted_fields(
    incident_session,
    incident_encryptor: FieldEncryptor,
) -> None:
    session, recipient_id, crisis_session_id = incident_session
    now = datetime.now(timezone.utc)
    guard = SafetyGuard(KeywordSafetyClassifier())
    collector = DebriefCollector(
        safety_guard=guard,
        crisis_flow=CrisisFlow(
            safety_guard=guard,
            resources=CrisisResourceDirectory([]),
            coordinator=NoOpCoordinator(),
            coach=DefaultCrisisCoach(),
        ),
        incident_records=IncidentRecordService(incident_encryptor),
    )
    draft = collector.start(
        session_id=crisis_session_id,
        recipient_id=recipient_id,
        resolved_at=now - timedelta(hours=2),
        occurred_at=now - timedelta(hours=3),
    )
    plan = CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE))
    for field, answer in (
        (DebriefField.DURATION, "10 minutes"),
        (DebriefField.SUSPECTED_TRIGGER, "I suspect it was missed sleep"),
        (DebriefField.WHAT_HELPED, "Quiet company and tea helped"),
    ):
        collector.update(
            draft,
            field=field,
            answer=answer,
            region="IN-MH",
            plan=plan,
        )
    incident = await collector.confirm(
        session,
        draft,
        duration_minutes=None,
        confirmed_at=now,
    )
    await session.commit()

    record = await session.get(IncidentRecord, incident.id)
    assert record is not None
    assert record.duration_minutes == 10
    assert record.encrypted_suspected_trigger != b"I suspect it was missed sleep"
    assert incident.suspected_trigger == "I suspect it was missed sleep"


@pytest.mark.asyncio
async def test_unconfirmed_or_incomplete_debrief_is_not_saved(
    incident_session,
    incident_encryptor: FieldEncryptor,
) -> None:
    session, recipient_id, crisis_session_id = incident_session
    now = datetime.now(timezone.utc)
    guard = SafetyGuard(KeywordSafetyClassifier())
    collector = DebriefCollector(
        safety_guard=guard,
        crisis_flow=CrisisFlow(
            safety_guard=guard,
            resources=CrisisResourceDirectory([]),
            coordinator=NoOpCoordinator(),
            coach=DefaultCrisisCoach(),
        ),
        incident_records=IncidentRecordService(incident_encryptor),
    )
    draft = collector.start(
        session_id=crisis_session_id,
        recipient_id=recipient_id,
        resolved_at=now,
        occurred_at=now,
    )

    with pytest.raises(ValueError, match="Review or skip"):
        await collector.confirm(
            session,
            draft,
            duration_minutes=None,
            confirmed_at=now,
        )
    assert await session.scalar(select(IncidentRecord)) is None
