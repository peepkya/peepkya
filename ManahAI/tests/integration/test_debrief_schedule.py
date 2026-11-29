from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio

from src.channels.base import DeliveryStatus
from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.core.security import FieldEncryptor
from src.models.db import (
    CaregiverRecord,
    CareRecipientRecord,
    CrisisSessionRecord,
    OutboxRecord,
    OutboxStatus,
)
from src.services.outbox import OutboxService
from src.workers.debrief_scheduler import DebriefPromptWorker, DebriefScheduler


class FakePromptSender:
    def __init__(self, status: DeliveryStatus = DeliveryStatus.DELIVERED) -> None:
        self.status = status
        self.sent: list[tuple] = []

    async def send(self, *, session_id, idempotency_key) -> DeliveryStatus:
        self.sent.append((session_id, idempotency_key))
        return self.status


@pytest_asyncio.fixture
async def schedule_context():
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    factory = build_session_factory(engine)
    encryptor = FieldEncryptor(
        "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
    )
    outbox = OutboxService(encryptor)
    async with factory() as session:
        caregiver_id = uuid4()
        recipient_id = uuid4()
        crisis_session_id = uuid4()
        session.add(
            CaregiverRecord(
                id=caregiver_id,
                phone_hash=f"hash-{caregiver_id}",
                encrypted_phone=b"encrypted",
                region_code="IN-MH",
            )
        )
        session.add(
            CareRecipientRecord(
                id=recipient_id,
                caregiver_id=caregiver_id,
                encrypted_alias=b"alias",
            )
        )
        session.add(
            CrisisSessionRecord(
                id=crisis_session_id,
                recipient_id=recipient_id,
                channel="web",
                started_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()
        yield factory, session, crisis_session_id, outbox
    await engine.dispose()


@pytest.mark.asyncio
async def test_debrief_prompt_is_durable_and_not_due_before_two_hours(
    schedule_context,
) -> None:
    factory, session, crisis_session_id, outbox = schedule_context
    now = datetime.now(timezone.utc)
    scheduler = DebriefScheduler(outbox)
    outbox_id = await scheduler.mark_resolved(
        session,
        crisis_session_id=crisis_session_id,
        resolved_at=now,
    )
    await session.commit()

    sender = FakePromptSender()
    worker = DebriefPromptWorker(outbox=outbox, sender=sender, sessions=factory)
    processed_early = await worker.run_due(now=now + timedelta(minutes=119))
    processed_due = await worker.run_due(now=now + timedelta(hours=2))

    assert processed_early == 0
    assert processed_due == 1
    assert len(sender.sent) == 1
    record = await session.get(OutboxRecord, outbox_id)
    assert record is not None
    assert record.status is OutboxStatus.SENT


@pytest.mark.asyncio
async def test_no_prompt_after_caregiver_already_initiated_debrief(
    schedule_context,
) -> None:
    factory, session, crisis_session_id, outbox = schedule_context
    now = datetime.now(timezone.utc)
    scheduler = DebriefScheduler(outbox)
    outbox_id = await scheduler.mark_resolved(
        session,
        crisis_session_id=crisis_session_id,
        resolved_at=now,
    )
    assert await scheduler.initiate(
        session,
        crisis_session_id=crisis_session_id,
        initiated_at=now + timedelta(minutes=5),
    )
    await session.commit()

    sender = FakePromptSender()
    worker = DebriefPromptWorker(outbox=outbox, sender=sender, sessions=factory)
    processed = await worker.run_due(now=now + timedelta(hours=2))

    assert processed == 1
    assert sender.sent == []
    record = await session.get(OutboxRecord, outbox_id)
    assert record is not None
    assert record.status is OutboxStatus.CANCELLED


@pytest.mark.asyncio
async def test_prompt_delivery_failure_is_not_marked_sent(schedule_context) -> None:
    factory, session, crisis_session_id, outbox = schedule_context
    now = datetime.now(timezone.utc)
    scheduler = DebriefScheduler(outbox)
    outbox_id = await scheduler.mark_resolved(
        session,
        crisis_session_id=crisis_session_id,
        resolved_at=now,
    )
    await session.commit()

    sender = FakePromptSender(DeliveryStatus.FAILED)
    worker = DebriefPromptWorker(outbox=outbox, sender=sender, sessions=factory)
    processed = await worker.run_due(now=now + timedelta(hours=2))

    assert processed == 1
    record = await session.get(OutboxRecord, outbox_id)
    assert record is not None
    assert record.status is OutboxStatus.FAILED
    assert record.last_error_code == "prompt_delivery_failed"
