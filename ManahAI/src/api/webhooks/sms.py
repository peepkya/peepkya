from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.channels.sms import SmsWebhookAdapter
from src.core.config import Settings
from src.services.inbound_events import InboundEventRegistry
from src.api.webhooks.whatsapp import InboundDispatcher


def create_sms_router(
    *,
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    dispatcher: InboundDispatcher,
    registry: InboundEventRegistry | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/webhook/sms", tags=["sms"])
    event_registry = registry or InboundEventRegistry()

    @router.post("")
    async def receive_sms(request: Request) -> dict[str, int]:
        secret = getattr(settings, "sms_webhook_secret", None)
        if not secret:
            raise HTTPException(status_code=503, detail="SMS webhook is not configured.")
        body = await request.body()
        adapter = SmsWebhookAdapter(secret)
        try:
            message = adapter.normalize(
                body=body,
                signature=request.headers.get("x-sms-signature"),
            )
        except ValueError as error:
            raise HTTPException(status_code=401, detail="SMS event could not be authenticated.") from error

        async with sessions() as session, session.begin():
            is_new = await event_registry.register(
                session,
                channel=message.channel.value,
                event_id=message.event_id,
            )
            if is_new:
                await dispatcher.dispatch(session, message)
        return {"accepted": int(is_new)}

    return router
