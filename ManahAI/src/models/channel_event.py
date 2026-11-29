"""Public channel event contracts; message bodies are excluded from repr output."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Channel(str, Enum):
    WHATSAPP = "whatsapp"
    SMS = "sms"
    WEB = "web"


class DeliveryStatus(str, Enum):
    QUEUED = "queued"
    DELIVERED = "delivered"
    FAILED = "failed"


@dataclass(frozen=True)
class InboundMessage:
    event_id: str
    channel: Channel
    caregiver_reference: str
    received_at: datetime
    text: str | None = field(default=None, repr=False)
    audio_media_reference: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise ValueError("Inbound event ID must not be empty.")
        if not self.caregiver_reference.strip():
            raise ValueError("Caregiver reference must not be empty.")
        if self.received_at.tzinfo is None or self.received_at.utcoffset() is None:
            raise ValueError("Inbound event timestamp must include a timezone.")

        has_text = self.text is not None and bool(self.text.strip())
        has_audio = (
            self.audio_media_reference is not None
            and bool(self.audio_media_reference.strip())
        )
        if has_text == has_audio:
            raise ValueError("Provide exactly one non-empty text or audio reference.")


@dataclass(frozen=True)
class OutboundMessage:
    message_id: str
    channel: Channel
    recipient_reference: str
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if not self.message_id.strip():
            raise ValueError("Outbound message ID must not be empty.")
        if not self.recipient_reference.strip():
            raise ValueError("Recipient reference must not be empty.")
        if not self.text.strip():
            raise ValueError("Outbound message text must not be empty.")


@dataclass(frozen=True)
class DeliveryResult:
    status: DeliveryStatus
    provider_message_reference: str | None = field(default=None, repr=False)
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.status is DeliveryStatus.FAILED and not self.error_code:
            raise ValueError("Failed delivery results require a safe error code.")

__all__ = [
    "Channel",
    "DeliveryResult",
    "DeliveryStatus",
    "InboundMessage",
    "OutboundMessage",
]
