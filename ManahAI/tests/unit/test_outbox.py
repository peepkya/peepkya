from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.core.security import FieldEncryptor
from src.models.db import OutboxRecord, OutboxStatus
from src.services.outbox import OutboxError, OutboxService


@pytest_asyncio.fixture
async def outbox_session() -> AsyncSession:
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    factory = build_session_factory(engine)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def outbox_service() -> OutboxService:
    return OutboxService(
        FieldEncryptor("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
    )


@pytest.mark.asyncio
async def test_outbox_deduplicates_and_encrypts_payload(
    outbox_session: AsyncSession,
    outbox_service: OutboxService,
) -> None:
    now = datetime.now(timezone.utc)
    payload = {"session_id": "opaque-session", "locale": "en"}
    first_id = await outbox_service.enqueue(
        outbox_session,
        idempotency_key="debrief:session-1",
        event_type="debrief_prompt",
        payload=payload,
        due_at=now,
    )
    second_id = await outbox_service.enqueue(
        outbox_session,
        idempotency_key="debrief:session-1",
        event_type="debrief_prompt",
        payload=payload,
        due_at=now,
    )
    record = await outbox_session.get(OutboxRecord, first_id)

    assert first_id == second_id
    assert record is not None
    assert b"opaque-session" not in record.encrypted_payload
    assert outbox_service.decrypt_payload(record) == payload


@pytest.mark.asyncio
async def test_claim_only_returns_due_pending_work_and_requires_claim_before_completion(
    outbox_session: AsyncSession,
    outbox_service: OutboxService,
) -> None:
    now = datetime.now(timezone.utc)
    due_id = await outbox_service.enqueue(
        outbox_session,
        idempotency_key="due",
        event_type="test",
        payload={"id": "due"},
        due_at=now - timedelta(seconds=1),
    )
    await outbox_service.enqueue(
        outbox_session,
        idempotency_key="future",
        event_type="test",
        payload={"id": "future"},
        due_at=now + timedelta(hours=1),
    )
    await outbox_session.commit()

    claimed = await outbox_service.claim_due(outbox_session, now=now)

    assert [record.id for record in claimed] == [due_id]
    assert claimed[0].status is OutboxStatus.CLAIMED
    assert claimed[0].attempts == 1
    pending = await outbox_session.scalar(
        select(OutboxRecord).where(OutboxRecord.idempotency_key == "future")
    )
    assert pending is not None
    with pytest.raises(OutboxError, match="Only claimed"):
        await outbox_service.mark_sent(
            outbox_session,
            pending,
            now=now,
        )


@pytest.mark.asyncio
async def test_claimed_work_reports_delivery_outcome(
    outbox_session: AsyncSession,
    outbox_service: OutboxService,
) -> None:
    now = datetime.now(timezone.utc)
    await outbox_service.enqueue(
        outbox_session,
        idempotency_key="alert",
        event_type="coordinator_alert",
        payload={"region": "IN-MH"},
        due_at=now,
    )
    await outbox_session.commit()
    claimed = await outbox_service.claim_due(outbox_session, now=now)

    await outbox_service.mark_failed(
        outbox_session,
        claimed[0],
        error_code="provider_unavailable",
    )
    await outbox_session.commit()
    refreshed = await outbox_session.scalar(
        select(OutboxRecord).where(OutboxRecord.id == claimed[0].id)
    )

    assert refreshed is not None
    assert refreshed.status is OutboxStatus.FAILED
    assert refreshed.last_error_code == "provider_unavailable"
