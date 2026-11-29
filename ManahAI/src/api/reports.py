from __future__ import annotations

import hmac
import uuid
from datetime import datetime, timezone
from typing import Protocol

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.api.web import SignedCaregiverSessions
from src.channels.base import ChannelClient, DeliveryResult, OutboundMessage
from src.services.action_approval import ActionApprovalService, ApprovalError
from src.services.incident_summary import IncidentSummary
from src.services.report_export import render_plain_text


class SummaryProvider(Protocol):
    async def get_summary(
        self,
        *,
        caregiver_id: uuid.UUID,
        recipient_id: uuid.UUID,
    ) -> IncidentSummary:
        """Return a summary only for a recipient owned by the caregiver."""


class FamilyMessageSender(Protocol):
    async def send(
        self,
        *,
        message: OutboundMessage,
    ) -> DeliveryResult:
        """Deliver an approved external-family message."""


class SummaryApprovalRequest(BaseModel):
    recipient_id: uuid.UUID
    family_recipient: str = Field(min_length=1, max_length=255)


class SummarySendRequest(BaseModel):
    approval_id: uuid.UUID
    family_recipient: str = Field(min_length=1, max_length=255)
    exact_content: str = Field(min_length=1, max_length=20_000)
    channel: str = Field(pattern="^(whatsapp|sms)$")


def create_report_router(
    *,
    caregiver_sessions: SignedCaregiverSessions,
    summary_provider: SummaryProvider,
    sessions: async_sessionmaker[AsyncSession],
    approval_service: ActionApprovalService,
    family_sender: FamilyMessageSender,
) -> APIRouter:
    router = APIRouter(prefix="/reports", tags=["reports"])

    async def authenticate(request: Request) -> uuid.UUID:
        token = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        identity = caregiver_sessions.verify(token)
        if identity is None:
            raise HTTPException(status_code=401, detail="A valid caregiver session is required.")
        return identity.caregiver_id

    async def verify_csrf(request: Request, token: str) -> None:
        cookie = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        if not hmac.compare_digest(token, caregiver_sessions.csrf_token(cookie)):
            raise HTTPException(status_code=403, detail="Request confirmation failed.")

    @router.get("/clinician-summary")
    async def preview_summary(
        request: Request,
        recipient_id: uuid.UUID,
    ) -> dict[str, object]:
        caregiver_id = await authenticate(request)
        summary = await summary_provider.get_summary(
            caregiver_id=caregiver_id,
            recipient_id=recipient_id,
        )
        text = render_plain_text(summary)
        return {
            "summary": text,
            "incident_count": len(summary.incidents),
            "pattern_count": len(summary.patterns),
        }

    @router.get("/clinician-summary/download")
    async def download_summary(
        request: Request,
        recipient_id: uuid.UUID,
    ) -> PlainTextResponse:
        caregiver_id = await authenticate(request)
        summary = await summary_provider.get_summary(
            caregiver_id=caregiver_id,
            recipient_id=recipient_id,
        )
        return PlainTextResponse(
            render_plain_text(summary),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="incident-summary.txt"'},
        )

    @router.post("/clinician-summary/approval")
    async def request_family_share_approval(
        request: Request,
        body: SummaryApprovalRequest,
    ) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        csrf = request.headers.get("x-csrf-token", "")
        await verify_csrf(request, csrf)
        summary = await summary_provider.get_summary(
            caregiver_id=caregiver_id,
            recipient_id=body.recipient_id,
        )
        exact_content = render_plain_text(summary)
        async with sessions() as session:
            approval_id = await approval_service.request(
                session,
                caregiver_id=caregiver_id,
                recipient=body.family_recipient,
                exact_content=exact_content,
                now=datetime.now(timezone.utc),
            )
            await session.commit()
        return {
            "approval_id": str(approval_id),
            "family_recipient": body.family_recipient,
            "exact_content": exact_content,
        }

    @router.post("/clinician-summary/send")
    async def send_summary_to_family(
        request: Request,
        body: SummarySendRequest,
    ) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        csrf = request.headers.get("x-csrf-token", "")
        await verify_csrf(request, csrf)
        from src.channels.base import Channel

        message = OutboundMessage(
            message_id=f"approved-summary-{body.approval_id}",
            channel=Channel(body.channel),
            recipient_reference=body.family_recipient,
            text=body.exact_content,
        )
        now = datetime.now(timezone.utc)
        async with sessions() as session:
            try:
                await approval_service.confirm(
                    session,
                    approval_id=body.approval_id,
                    caregiver_id=caregiver_id,
                    now=now,
                )
                await approval_service.consume_for_send(
                    session,
                    approval_id=body.approval_id,
                    caregiver_id=caregiver_id,
                    recipient=message.recipient_reference,
                    exact_content=message.text,
                    now=now,
                )
            except ApprovalError as error:
                await session.rollback()
                raise HTTPException(status_code=403, detail="Caregiver confirmation is required.") from error
            await session.commit()

        result = await family_sender.send(message=message)
        if result.status.value == "failed":
            raise HTTPException(status_code=502, detail="Approved message delivery failed.")
        return {"status": result.status.value}

    return router
