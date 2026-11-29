from __future__ import annotations

from typing import Protocol

from src.models.channel_event import (
    Channel,
    DeliveryResult,
    DeliveryStatus,
    InboundMessage,
    OutboundMessage,
)


__all__ = [
    "Channel",
    "ChannelClient",
    "DeliveryResult",
    "DeliveryStatus",
    "InboundEventHandler",
    "InboundMessage",
    "OutboundMessage",
]


class ChannelClient(Protocol):
    def send(self, message: OutboundMessage) -> DeliveryResult:
        """Send a normalized outbound message through one channel."""


class InboundEventHandler(Protocol):
    def handle(self, event: InboundMessage) -> None:
        """Pass a normalized inbound event to application processing."""
