from __future__ import annotations

import hashlib
import hmac
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Protocol

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.channels.base import Channel, InboundMessage
from src.core.config import Settings
from src.services.inbound_events import InboundEventRegistry


class InboundDispatcher(Protocol):
    async def dispatch(self, session: AsyncSession, message: InboundMessage) -> None:
        """Persist normalized inbound work in the same transaction as dedupe."""


class CallbackDispatcher:
    def __init__(
        self,
        callback: Callable[[AsyncSession, InboundMessage], Awaitable[None]],
    ) -> None:
        self._callback = callback

    async def dispatch(self, session: AsyncSession, message: InboundMessage) -> None:
        await self._callback(session, message)


def verify_whatsapp_signature(body: bytes, signature: str | None, app_secret: str) -> bool:
    if not signature or not signature.startswith("sha256=") or not app_secret:
        return False
    expected = hmac.new(
        app_secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature[7:], expected)


def create_whatsapp_router(
    *,
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    dispatcher: InboundDispatcher,
    registry: InboundEventRegistry | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/webhook/whatsapp", tags=["whatsapp"])
    event_registry = registry or InboundEventRegistry()

    @router.get("")
    async def verify_webhook(request: Request) -> PlainTextResponse:
        query = request.query_params
        if query.get("hub.mode") != "subscribe":
            raise HTTPException(status_code=400, detail="Invalid verification request.")
        expected = settings.whatsapp_verify_token
        supplied = query.get("hub.verify_token", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            raise HTTPException(status_code=403, detail="Webhook verification failed.")
        challenge = query.get("hub.challenge")
        if challenge is None:
            raise HTTPException(status_code=400, detail="Missing verification challenge.")
        return PlainTextResponse(challenge)

    @router.post("")
    async def receive_webhook(request: Request) -> dict[str, int]:
        if not settings.whatsapp_app_secret:
            raise HTTPException(status_code=503, detail="WhatsApp webhook is not configured.")
        body = await request.body()
        if not verify_whatsapp_signature(
            body,
            request.headers.get("x-hub-signature-256"),
            settings.whatsapp_app_secret,
        ):
            raise HTTPException(status_code=401, detail="Invalid webhook signature.")
        try:
            payload = await request.json()
            messages = parse_whatsapp_messages(payload, settings.whatsapp_app_secret)
        except (ValueError, TypeError, KeyError) as error:
            raise HTTPException(status_code=400, detail="Invalid WhatsApp event.") from error

        accepted = 0
        async with sessions() as session, session.begin():
            for message in messages:
                is_new = await event_registry.register(
                    session,
                    channel=message.channel.value,
                    event_id=message.event_id,
                )
                if not is_new:
                    continue
                await dispatcher.dispatch(session, message)
                accepted += 1
        return {"accepted": accepted}

    return router


def parse_whatsapp_messages(
    payload: object,
    identity_key: str,
) -> tuple[InboundMessage, ...]:
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        raise ValueError("Unexpected WhatsApp webhook object.")
    messages_out: list[InboundMessage] = []
    entries = payload.get("entry", [])
    if not isinstance(entries, list):
        raise ValueError("Invalid WhatsApp entry list.")
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid WhatsApp entry.")
        changes = entry.get("changes", [])
        if not isinstance(changes, list):
            raise ValueError("Invalid WhatsApp changes list.")
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("Invalid WhatsApp change.")
            value = change.get("value", {})
            if not isinstance(value, dict):
                raise ValueError("Invalid WhatsApp value.")
            messages = value.get("messages", [])
            if not isinstance(messages, list):
                raise ValueError("Invalid WhatsApp messages list.")
            for message in messages:
                messages_out.append(_parse_whatsapp_message(message, identity_key))
    return tuple(messages_out)


def _parse_whatsapp_message(message: object, identity_key: str) -> InboundMessage:
    if not isinstance(message, dict):
        raise ValueError("Invalid WhatsApp message.")
    event_id = _required_string(message, "id")
    sender = _required_string(message, "from")
    timestamp = _required_string(message, "timestamp")
    try:
        received_at = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("Invalid WhatsApp timestamp.") from error
    sender_reference = hmac.new(
        identity_key.encode("utf-8"),
        sender.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    kind = message.get("type")
    if kind == "text":
        content = message.get("text")
        if not isinstance(content, dict):
            raise ValueError("Invalid WhatsApp text message.")
        text = _required_string(content, "body")
        return InboundMessage(
            event_id=event_id,
            channel=Channel.WHATSAPP,
            caregiver_reference=sender_reference,
            received_at=received_at,
            text=text,
        )
    if kind == "audio":
        audio = message.get("audio")
        if not isinstance(audio, dict):
            raise ValueError("Invalid WhatsApp audio message.")
        media_id = _required_string(audio, "id")
        return InboundMessage(
            event_id=event_id,
            channel=Channel.WHATSAPP,
            caregiver_reference=sender_reference,
            received_at=received_at,
            audio_media_reference=media_id,
        )
    raise ValueError("Unsupported WhatsApp message type.")


def _required_string(value: dict, key: str) -> str:
    content = value.get(key)
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f"Missing WhatsApp {key}.")
    return content.strip()
