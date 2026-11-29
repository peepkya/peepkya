from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.base import Channel, InboundMessage, OutboundMessage
from src.core.database import build_engine, build_session_factory, create_schema_for_tests
from src.models.db import CaregiverRecord
from src.services.action_approval import ActionApprovalService, ApprovalError
from src.services.inbound_events import InboundEventRegistry


@pytest_asyncio.fixture
async def contract_session() -> AsyncSession:
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    factory = build_session_factory(engine)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_duplicate_provider_event_is_processed_only_once(
    contract_session: AsyncSession,
) -> None:
    registry = InboundEventRegistry()
    message = InboundMessage(
        event_id="provider-event-1",
        channel=Channel.WHATSAPP,
        caregiver_reference="opaque-caregiver",
        received_at=datetime.now(timezone.utc),
        text="Help",
    )

    assert await registry.register(
        contract_session,
        channel=message.channel.value,
        event_id=message.event_id,
    )
    assert not await registry.register(
        contract_session,
        channel=message.channel.value,
        event_id=message.event_id,
    )


@pytest.mark.asyncio
async def test_external_message_contract_requires_one_shot_caregiver_approval(
    contract_session: AsyncSession,
) -> None:
    caregiver_id = uuid4()
    contract_session.add(
        CaregiverRecord(
            id=caregiver_id,
            phone_hash="fake-caregiver",
            encrypted_phone=b"ciphertext",
            region_code="IN-MH",
        )
    )
    await contract_session.commit()
    approval = ActionApprovalService(digest_key=b"b" * 32)
    message = OutboundMessage(
        message_id="outbound-1",
        channel=Channel.WHATSAPP,
        recipient_reference="family-contact-opaque",
        text="Can you accompany us to the appointment?",
    )
    now = datetime.now(timezone.utc)
    approval_id = await approval.request(
        contract_session,
        caregiver_id=caregiver_id,
        recipient=message.recipient_reference,
        exact_content=message.text,
        now=now,
    )

    with pytest.raises(ApprovalError):
        await approval.consume_for_send(
            contract_session,
            approval_id=approval_id,
            caregiver_id=caregiver_id,
            recipient=message.recipient_reference,
            exact_content=message.text,
            now=now,
        )
