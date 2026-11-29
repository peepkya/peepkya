from src.channels.base import (
    Channel,
    DeliveryResult,
    DeliveryStatus,
    OutboundMessage,
)


class FakeChannelClient:
    def __init__(
        self,
        *,
        status: DeliveryStatus = DeliveryStatus.DELIVERED,
    ) -> None:
        self.status = status
        self.sent_messages: list[OutboundMessage] = []

    def send(self, message: OutboundMessage) -> DeliveryResult:
        self.sent_messages.append(message)
        if self.status is DeliveryStatus.FAILED:
            return DeliveryResult(
                status=self.status,
                error_code="fake_delivery_failure",
            )
        provider_reference = (
            f"fake-{message.message_id}"
            if self.status is DeliveryStatus.DELIVERED
            else None
        )
        return DeliveryResult(
            status=self.status,
            provider_message_reference=provider_reference,
        )


class FakeChannelRegistry:
    def __init__(self) -> None:
        self._clients = {channel: FakeChannelClient() for channel in Channel}

    def for_channel(self, channel: Channel) -> FakeChannelClient:
        return self._clients[channel]
