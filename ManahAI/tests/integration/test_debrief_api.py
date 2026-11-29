import asyncio
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import URL

from src.agents.crisis_flow import CrisisFlow, DefaultCrisisCoach
from src.agents.debrief import DebriefCollector
from src.agents.safety_guard import KeywordSafetyClassifier, SafetyGuard
from src.api.debrief import create_debrief_router
from src.api.web import SignedCaregiverSessions
from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.core.security import FieldEncryptor
from src.models.crisis import CrisisPlan, Strategy
from src.models.db import (
    CaregiverRecord,
    CareRecipientRecord,
    CrisisSessionRecord,
    DebriefDraftRecord,
    IncidentRecord,
)
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory
from src.services.incidents import IncidentRecordService
from src.services.outbox import OutboxService
from src.workers.debrief_scheduler import DebriefScheduler


ENCRYPTION_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="


class NoOpCoordinator:
    def alert(self, *, region, categories) -> AlertOutcome:
        return AlertOutcome.NOT_CONFIGURED


class FakeContextResolver:
    async def get_context(self, session_id):
        return "IN-MH", CrisisPlan((Strategy.SPEAK_CALMLY, Strategy.GIVE_SPACE))


def _client(database_path):
    engine = build_engine(
        URL.create("sqlite+aiosqlite", database=str(database_path)).render_as_string(
            hide_password=False
        )
    )
    asyncio.run(create_schema_for_tests(engine))
    sessions = build_session_factory(engine)
    caregiver_id = uuid4()
    recipient_id = uuid4()
    crisis_session_id = uuid4()
    now = datetime.now(timezone.utc)

    async def seed():
        async with sessions() as session:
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
                    started_at=now - timedelta(hours=3),
                    resolved_at=now - timedelta(hours=2),
                )
            )
            await session.commit()

    asyncio.run(seed())
    asyncio.run(engine.dispose())

    key = FieldEncryptor(ENCRYPTION_KEY)
    guard = SafetyGuard(KeywordSafetyClassifier())
    collector = DebriefCollector(
        safety_guard=guard,
        crisis_flow=CrisisFlow(
            safety_guard=guard,
            resources=CrisisResourceDirectory([]),
            coordinator=NoOpCoordinator(),
            coach=DefaultCrisisCoach(),
        ),
        incident_records=IncidentRecordService(key),
    )
    caregiver_sessions = SignedCaregiverSessions(b"s" * 32)
    cookie = caregiver_sessions.issue(
        caregiver_id=caregiver_id,
        region="IN-MH",
        expires_at=int(time.time()) + 600,
    )
    app = FastAPI()
    app.include_router(
        create_debrief_router(
            caregiver_sessions=caregiver_sessions,
            sessions=sessions,
            collector=collector,
            scheduler=DebriefScheduler(OutboxService(key)),
            context_resolver=FakeContextResolver(),
            encryptor=key,
        )
    )
    client = TestClient(app)
    client.cookies.set(SignedCaregiverSessions.COOKIE_NAME, cookie)
    csrf = caregiver_sessions.csrf_token(cookie)
    return client, sessions, caregiver_sessions, caregiver_id, crisis_session_id, csrf


def test_debrief_api_persists_encrypted_answers_and_requires_confirmation(tmp_path) -> None:
    client, sessions, _, _, crisis_session_id, csrf = _client(tmp_path / "debrief.db")
    headers = {"x-csrf-token": csrf}
    started = client.post(f"/debrief/{crisis_session_id}/start", headers=headers)
    assert started.status_code == 200
    assert started.json()["ai_disclosure"] == "AI assistant, not a human counselor."
    assert "long" in started.json()["prompt"]

    duration = client.post(
        f"/debrief/{crisis_session_id}/answer",
        json={"field": "duration", "answer": "12 minutes"},
        headers=headers,
    )
    trigger = client.post(
        f"/debrief/{crisis_session_id}/answer",
        json={"field": "suspected_trigger", "answer": "I think it may be missed sleep"},
        headers=headers,
    )
    stored = asyncio.run(_get_draft(sessions, crisis_session_id))
    assert b"I think it may be missed sleep" not in stored.encrypted_payload
    assert trigger.json()["prompt"].endswith("What seemed to help?")
    corrected = client.post(
        f"/debrief/{crisis_session_id}/answer",
        json={"field": "suspected_trigger", "answer": "I think it may be long travel"},
        headers=headers,
    )
    assert corrected.status_code == 200
    assert corrected.json()["prompt"].endswith("What seemed to help?")

    incomplete = client.post(
        f"/debrief/{crisis_session_id}/confirm",
        json={},
        headers=headers,
    )
    assert incomplete.status_code == 422
    assert asyncio.run(_incident_count(sessions)) == 0

    helped = client.post(
        f"/debrief/{crisis_session_id}/answer",
        json={"field": "what_helped", "answer": "Quiet company and a calm setting helped me"},
        headers=headers,
    )
    confirmed = client.post(
        f"/debrief/{crisis_session_id}/confirm",
        json={},
        headers=headers,
    )

    assert duration.status_code == trigger.status_code == helped.status_code == 200
    assert helped.json()["status"] == "ready_to_confirm"
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "saved"
    assert asyncio.run(_incident_count(sessions)) == 1
    assert asyncio.run(_get_draft(sessions, crisis_session_id)) is None
    assert asyncio.run(_saved_trigger(sessions)) == "I think it may be long travel"


def test_debrief_api_rejects_non_owner_and_requires_csrf(tmp_path) -> None:
    client, _, caregiver_sessions, _, crisis_session_id, _ = _client(
        tmp_path / "debrief-auth.db"
    )
    other_cookie = caregiver_sessions.issue(
        caregiver_id=uuid4(),
        region="IN-MH",
        expires_at=int(time.time()) + 600,
    )
    client.cookies.set(SignedCaregiverSessions.COOKIE_NAME, other_cookie)
    csrf = caregiver_sessions.csrf_token(
        other_cookie
    )

    no_csrf = client.post(f"/debrief/{crisis_session_id}/start")
    not_owner = client.post(f"/debrief/{crisis_session_id}/start", headers={"x-csrf-token": csrf})

    assert no_csrf.status_code == 403
    assert not_owner.status_code == 404


def test_emergency_answer_interrupts_debrief_and_is_not_saved(tmp_path) -> None:
    client, sessions, _, _, crisis_session_id, csrf = _client(tmp_path / "debrief-risk.db")
    headers = {"x-csrf-token": csrf}
    client.post(f"/debrief/{crisis_session_id}/start", headers=headers)

    escalation = client.post(
        f"/debrief/{crisis_session_id}/answer",
        json={"field": "suspected_trigger", "answer": "I want to kill myself"},
        headers=headers,
    )

    assert escalation.status_code == 200
    assert escalation.json()["status"] == "escalated"
    assert escalation.json()["escalation_status"] == "alert_not_configured"
    stored = asyncio.run(_get_draft(sessions, crisis_session_id))
    assert b"I want to kill myself" not in stored.encrypted_payload


async def _get_draft(sessions, crisis_session_id):
    async with sessions() as session:
        return await session.get(DebriefDraftRecord, crisis_session_id)


async def _incident_count(sessions) -> int:
    async with sessions() as session:
        return len((await session.scalars(select(IncidentRecord))).all())


async def _saved_trigger(sessions) -> str | None:
    async with sessions() as session:
        record = await session.scalar(select(IncidentRecord))
        if record is None or record.encrypted_suspected_trigger is None:
            return None
        return FieldEncryptor(ENCRYPTION_KEY).decrypt(
            record.encrypted_suspected_trigger.decode("ascii")
        )
