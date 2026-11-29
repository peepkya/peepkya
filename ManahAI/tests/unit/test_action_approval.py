from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.models.db import CaregiverRecord
from src.services.action_approval import ActionApprovalService, ApprovalError


@pytest.fixture
def approval_service() -> ActionApprovalService:
    return ActionApprovalService(digest_key=b"a" * 32)


@pytest_asyncio.fixture
async def approval_context():
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    factory = build_session_factory(engine)
    async with factory() as session:
        caregiver_id = uuid4()
        session.add(
            CaregiverRecord(
                id=caregiver_id,
                phone_hash="opaque-hash",
                encrypted_phone=b"encrypted",
                region_code="IN-MH",
            )
        )
        await session.commit()
        yield session, caregiver_id
    await engine.dispose()


@pytest.mark.asyncio
async def test_requires_fresh_confirmation_matching_exact_recipient_and_content(
    approval_context,
    approval_service: ActionApprovalService,
) -> None:
    session, caregiver_id = approval_context
    now = datetime.now(timezone.utc)
    approval_id = await approval_service.request(
        session,
        caregiver_id=caregiver_id,
        recipient="sister-contact",
        exact_content="Can you bring dinner at 6?",
        now=now,
    )
    await session.commit()

    with pytest.raises(ApprovalError, match="confirmation"):
        await approval_service.consume_for_send(
            session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient="sister-contact",
            exact_content="Can you bring dinner at 6?",
            now=now,
        )

    await approval_service.confirm(
        session,
        approval_id=approval_id,
        caregiver_id=caregiver_id,
        now=now + timedelta(seconds=1),
    )
    with pytest.raises(ApprovalError, match="recipient"):
        await approval_service.consume_for_send(
            session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient="brother-contact",
            exact_content="Can you bring dinner at 6?",
            now=now + timedelta(seconds=2),
        )
    with pytest.raises(ApprovalError, match="content"):
        await approval_service.consume_for_send(
            session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient="sister-contact",
            exact_content="Please bring the medicine instead.",
            now=now + timedelta(seconds=2),
        )

    await approval_service.consume_for_send(
        session,
        approval_id=approval_id,
        caregiver_id=caregiver_id,
        recipient="sister-contact",
        exact_content="Can you bring dinner at 6?",
        now=now + timedelta(seconds=2),
    )
    await session.commit()

    with pytest.raises(ApprovalError, match="confirmation"):
        await approval_service.consume_for_send(
            session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient="sister-contact",
            exact_content="Can you bring dinner at 6?",
            now=now + timedelta(seconds=3),
        )


@pytest.mark.asyncio
async def test_approval_expires_and_is_bound_to_caregiver(
    approval_context,
    approval_service: ActionApprovalService,
) -> None:
    session, caregiver_id = approval_context
    now = datetime.now(timezone.utc)
    approval_id = await approval_service.request(
        session,
        caregiver_id=caregiver_id,
        recipient="family-opaque",
        exact_content="Please call me",
        now=now,
    )
    await session.commit()

    with pytest.raises(ApprovalError, match="unavailable"):
        await approval_service.confirm(
            session,
            approval_id=approval_id,
            caregiver_id=uuid4(),
            now=now,
        )
    await approval_service.confirm(
        session,
        approval_id=approval_id,
        caregiver_id=caregiver_id,
        now=now,
    )
    with pytest.raises(ApprovalError, match="expired"):
        await approval_service.consume_for_send(
            session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient="family-opaque",
            exact_content="Please call me",
            now=now + timedelta(minutes=11),
        )
