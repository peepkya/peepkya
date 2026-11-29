from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from src.api.webhooks.whatsapp import parse_whatsapp_messages, verify_whatsapp_signature
from src.channels.base import Channel, DeliveryResult, DeliveryStatus, OutboundMessage


@dataclass(frozen=True)
class WhatsAppWebhookAdapter:
    app_secret: str

    def normalize(
        self,
        *,
        body: bytes,
        signature: str | None,
    ):
        if not verify_whatsapp_signature(body, signature, self.app_secret):
            raise ValueError("WhatsApp webhook signature is invalid.")
        import json

        return parse_whatsapp_messages(json.loads(body), self.app_secret)


class WhatsAppApiClient:
    def __init__(self, *, access_token: str, phone_number_id: str, http_client) -> None:
        if not access_token or not phone_number_id:
            raise ValueError("WhatsApp API credentials must be configured.")
        self._token = access_token
        self._phone_number_id = phone_number_id
        self._http = http_client

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel is not Channel.WHATSAPP:
            raise ValueError("WhatsApp client only accepts WhatsApp messages.")
        response = self._http.post(
            f"https://graph.facebook.com/v21.0/{self._phone_number_id}/messages",
            json={
                "messaging_product": "whatsapp",
                "to": message.recipient_reference,
                "type": "text",
                "text": {"body": message.text},
            },
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=3.0,
        )
        if response.status_code < 200 or response.status_code >= 300:
            return DeliveryResult(status=DeliveryStatus.FAILED, error_code="provider_rejected")
        response_payload = response.json()
        provider_id = None
        messages = response_payload.get("messages")
        if isinstance(messages, list) and messages and isinstance(messages[0], dict):
            provider_id = messages[0].get("id")
        return DeliveryResult(
            status=DeliveryStatus.QUEUED,
            provider_message_reference=provider_id,
        )


def sign_webhook_body(body: bytes, app_secret: str) -> str:
    signature = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={signature}"
