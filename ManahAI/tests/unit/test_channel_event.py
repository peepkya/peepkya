from datetime import datetime, timezone

import pytest

from src.channels.base import (
    Channel,
    DeliveryStatus,
    InboundMessage,
    OutboundMessage,
)


def test_inbound_text_event_normalizes_and_hides_body_from_repr() -> None:
    event = InboundMessage(
        event_id="evt-1",
        channel=Channel.WHATSAPP,
        caregiver_reference="caregiver-opaque",
        received_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
        text="a private message",
    )

    assert "a private message" not in repr(event)
    assert event.channel is Channel.WHATSAPP


def test_inbound_message_requires_exactly_one_content_type() -> None:
    base = {
        "event_id": "evt-1",
        "channel": Channel.SMS,
        "caregiver_reference": "caregiver-opaque",
        "received_at": datetime(2026, 11, 28, tzinfo=timezone.utc),
    }

    with pytest.raises(ValueError, match="exactly one"):
        InboundMessage(**base)

    with pytest.raises(ValueError, match="exactly one"):
        InboundMessage(**base, text="hello", audio_media_reference="media-1")


def test_inbound_message_requires_timezone_aware_timestamp() -> None:
    with pytest.raises(ValueError, match="timezone"):
        InboundMessage(
            event_id="evt-1",
            channel=Channel.WEB,
            caregiver_reference="caregiver-opaque",
            received_at=datetime(2026, 11, 28),
            text="hello",
        )


def test_failed_delivery_requires_non_sensitive_error_code() -> None:
    from src.channels.base import DeliveryResult

    with pytest.raises(ValueError, match="safe error code"):
        DeliveryResult(status=DeliveryStatus.FAILED)


def test_fake_channel_client_records_and_returns_delivery(fake_channel_client) -> None:
    message = OutboundMessage(
        message_id="msg-1",
        channel=Channel.SMS,
        recipient_reference="recipient-opaque",
        text="AI disclosure and brief support",
    )

    result = fake_channel_client.send(message)

    assert result.status is DeliveryStatus.DELIVERED
    assert fake_channel_client.sent_messages == [message]
