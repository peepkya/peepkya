from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import httpx

from src.channels.base import Channel, DeliveryResult, DeliveryStatus, InboundMessage, OutboundMessage


class SmsHttpClient(Protocol):
    def post(self, url: str, *, json: dict, headers: dict, timeout: float):
        """Send a provider-neutral SMS API request."""


@dataclass(frozen=True)
class SmsWebhookAdapter:
    signing_secret: str

    def normalize(self, *, body: bytes, signature: str | None) -> InboundMessage:
        if not verify_sms_signature(body, signature, self.signing_secret):
            raise ValueError("SMS webhook signature is invalid.")
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError("SMS webhook payload is invalid.") from error
        if not isinstance(payload, dict):
            raise ValueError("SMS webhook payload must be an object.")
        event_id = _required_string(payload, "event_id")
        sender = _required_string(payload, "from")
        text = _required_string(payload, "text")
        try:
            received_at = datetime.fromisoformat(
                _required_string(payload, "timestamp").replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ValueError("SMS timestamp must be ISO-8601.") from error
        if received_at.tzinfo is None or received_at.utcoffset() is None:
            raise ValueError("SMS timestamp must include a timezone.")
        caregiver_reference = hmac.new(
            self.signing_secret.encode(),
            sender.encode(),
            hashlib.sha256,
        ).hexdigest()
        return InboundMessage(
            event_id=event_id,
            channel=Channel.SMS,
            caregiver_reference=caregiver_reference,
            received_at=received_at.astimezone(timezone.utc),
            text=text,
        )


def verify_sms_signature(body: bytes, signature: str | None, secret: str) -> bool:
    if not signature or not secret:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    supplied = signature.removeprefix("sha256=")
    return hmac.compare_digest(supplied, expected)


class ProviderNeutralSmsClient:
    def __init__(
        self,
        *,
        endpoint: str,
        api_token: str,
        http_client: SmsHttpClient,
    ) -> None:
        if not endpoint.startswith("https://") or not api_token:
            raise ValueError("SMS endpoint must be HTTPS and have a configured token.")
        self._endpoint = endpoint
        self._api_token = api_token
        self._http = http_client

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel is not Channel.SMS:
            raise ValueError("SMS client only accepts SMS messages.")
        try:
            response = self._http.post(
                self._endpoint,
                json={
                    "to": message.recipient_reference,
                    "text": message.text,
                    "client_message_id": message.message_id,
                },
                headers={"Authorization": f"Bearer {self._api_token}"},
                timeout=3.0,
            )
        except httpx.HTTPError:
            return DeliveryResult(
                status=DeliveryStatus.FAILED,
                error_code="provider_unavailable",
            )
        if response.status_code < 200 or response.status_code >= 300:
            return DeliveryResult(
                status=DeliveryStatus.FAILED,
                error_code="provider_rejected",
            )
        return DeliveryResult(status=DeliveryStatus.QUEUED)


def sign_sms_body(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _required_string(payload: dict, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"SMS webhook is missing {key}.")
    return value.strip()
