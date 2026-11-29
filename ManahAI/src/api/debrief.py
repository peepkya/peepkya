from __future__ import annotations

import asyncio
import hmac
import json
import re
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agents.debrief import (
    DebriefCollector,
    DebriefDraft,
    DebriefField,
    DebriefStatus,
)
from src.api.web import SignedCaregiverSessions
from src.core.security import FieldEncryptor
from src.models.crisis import CrisisPlan
from src.models.db import (
    CareRecipientRecord,
    CrisisSessionRecord,
    DebriefDraftRecord,
)
from src.services.incidents import ConfirmedIncident
from src.services.transcription import TranscriptionService
from src.workers.debrief_scheduler import DebriefScheduler

AI_DISCLOSURE = "AI assistant, not a human counselor."


class DebriefContextResolver(Protocol):
    async def get_context(self, session_id: UUID) -> tuple[str, CrisisPlan | None]:
        """Return the configured region and caregiver-confirmed crisis plan."""


class AnswerRequest(BaseModel):
    field: DebriefField
    answer: str = Field(min_length=1, max_length=2000)


class SkipRequest(BaseModel):
    field: DebriefField


class ConfirmRequest(BaseModel):
    duration_minutes: int | None = Field(default=None, ge=0, le=7 * 24 * 60)


def create_debrief_router(
    *,
    caregiver_sessions: SignedCaregiverSessions,
    sessions: async_sessionmaker[AsyncSession],
    collector: DebriefCollector,
    scheduler: DebriefScheduler,
    context_resolver: DebriefContextResolver,
    encryptor: FieldEncryptor,
    transcription: TranscriptionService | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/debrief", tags=["debrief"])

    async def authenticate(request: Request) -> UUID:
        token = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        identity = caregiver_sessions.verify(token)
        if identity is None:
            raise HTTPException(status_code=401, detail="A valid caregiver session is required.")
        return identity.caregiver_id

    async def verify_csrf(request: Request) -> None:
        cookie = request.cookies.get(SignedCaregiverSessions.COOKIE_NAME, "")
        supplied = request.headers.get("x-csrf-token", "")
        expected = caregiver_sessions.csrf_token(cookie)
        if not hmac.compare_digest(supplied, expected):
            raise HTTPException(status_code=403, detail="Request confirmation failed.")

    async def owned_session(
        session: AsyncSession,
        *,
        caregiver_id: UUID,
        crisis_session_id: UUID,
    ) -> CrisisSessionRecord:
        result = await session.execute(
            select(CrisisSessionRecord)
            .join(CareRecipientRecord)
            .where(
                CrisisSessionRecord.id == crisis_session_id,
                CareRecipientRecord.caregiver_id == caregiver_id,
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            raise HTTPException(status_code=404, detail="Resolved crisis session was not found.")
        if record.resolved_at is None or record.status != "resolved":
            raise HTTPException(status_code=409, detail="Mark the episode resolved before debrief.")
        return record

    def encrypted_payload(draft: DebriefDraft) -> bytes:
        payload = {
            "session_id": str(draft.session_id),
            "recipient_id": str(draft.recipient_id),
            "occurred_at": draft.occurred_at.isoformat(),
            "answers": {field.value: value for field, value in draft.answers.items()},
            "skipped": sorted(field.value for field in draft.skipped),
            "interrupted": draft.interrupted,
        }
        return encryptor.encrypt(
                json.dumps(payload, separators=(",", ":"), sort_keys=True)
            ).encode("ascii")

    def load_draft(record: DebriefDraftRecord) -> DebriefDraft:
        try:
            payload = json.loads(encryptor.decrypt(record.encrypted_payload.decode("ascii")))
            return DebriefDraft(
                session_id=UUID(payload["session_id"]),
                recipient_id=UUID(payload["recipient_id"]),
                occurred_at=datetime.fromisoformat(payload["occurred_at"]),
                answers={
                    DebriefField(key): value
                    for key, value in payload["answers"].items()
                },
                skipped={DebriefField(value) for value in payload["skipped"]},
                interrupted=payload["interrupted"],
            )
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
            raise RuntimeError("Stored debrief draft could not be decrypted.") from error

    def result(status: DebriefStatus, prompt: str) -> dict[str, str]:
        return {
            "status": status.value,
            "prompt": f"{AI_DISCLOSURE} {prompt}",
            "ai_disclosure": AI_DISCLOSURE,
        }

    @router.post("/{crisis_session_id}/start")
    async def start_debrief(crisis_session_id: UUID, request: Request) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        await verify_csrf(request)
        async with sessions() as session, session.begin():
            crisis_session = await owned_session(
                session,
                caregiver_id=caregiver_id,
                crisis_session_id=crisis_session_id,
            )
            existing = await session.get(DebriefDraftRecord, crisis_session_id)
            if existing is not None:
                draft = load_draft(existing)
                if draft.interrupted:
                    return result(DebriefStatus.ESCALATED, "This debrief was interrupted for safety.")
                return result(collector.status(draft), collector.next_prompt(draft))

            started = await scheduler.initiate(
                session,
                crisis_session_id=crisis_session_id,
                initiated_at=datetime.now(timezone.utc),
            )
            if not started:
                raise HTTPException(status_code=409, detail="Debrief has already been started.")
            draft = collector.start(
                session_id=crisis_session_id,
                recipient_id=crisis_session.recipient_id,
                resolved_at=_stored_as_utc(crisis_session.resolved_at),
                occurred_at=_stored_as_utc(crisis_session.started_at),
            )
            session.add(
                DebriefDraftRecord(
                    crisis_session_id=crisis_session_id,
                    encrypted_payload=encrypted_payload(draft),
                    updated_at=datetime.now(timezone.utc),
                )
            )
            return result(DebriefStatus.COLLECTING, collector.QUESTIONS[DebriefField.DURATION])

    @router.post("/{crisis_session_id}/answer")
    async def answer_debrief(
        crisis_session_id: UUID,
        body: AnswerRequest,
        request: Request,
    ) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        await verify_csrf(request)
        async with sessions() as session, session.begin():
            await owned_session(
                session,
                caregiver_id=caregiver_id,
                crisis_session_id=crisis_session_id,
            )
            record = await session.get(DebriefDraftRecord, crisis_session_id)
            if record is None:
                raise HTTPException(status_code=409, detail="Start the debrief first.")
            draft = load_draft(record)
            region, plan = await context_resolver.get_context(crisis_session_id)
            try:
                update = collector.update(
                    draft,
                    field=body.field,
                    answer=body.answer,
                    region=region,
                    plan=plan,
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            record.encrypted_payload = encrypted_payload(draft)
            record.updated_at = datetime.now(timezone.utc)
            response = {
                "status": update.status.value,
                "prompt": f"{AI_DISCLOSURE} {update.prompt}",
                "ai_disclosure": AI_DISCLOSURE,
            }
            if update.escalation is not None:
                response["escalation_status"] = (
                    update.escalation.escalation_status.value
                    if update.escalation.escalation_status
                    else "unknown"
                )
            return response

    @router.post("/{crisis_session_id}/skip")
    async def skip_debrief(
        crisis_session_id: UUID,
        body: SkipRequest,
        request: Request,
    ) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        await verify_csrf(request)
        async with sessions() as session, session.begin():
            await owned_session(
                session,
                caregiver_id=caregiver_id,
                crisis_session_id=crisis_session_id,
            )
            record = await session.get(DebriefDraftRecord, crisis_session_id)
            if record is None:
                raise HTTPException(status_code=409, detail="Start the debrief first.")
            draft = load_draft(record)
            try:
                update = collector.skip(draft, body.field)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            record.encrypted_payload = encrypted_payload(draft)
            record.updated_at = datetime.now(timezone.utc)
            return result(update.status, update.prompt)

    @router.post("/{crisis_session_id}/voice/{field}")
    async def transcribe_debrief_answer(
        crisis_session_id: UUID,
        field: DebriefField,
        request: Request,
    ) -> dict[str, object]:
        caregiver_id = await authenticate(request)
        await verify_csrf(request)
        if transcription is None:
            raise HTTPException(status_code=503, detail="Voice debrief is not configured.")
        async with sessions() as session:
            await owned_session(
                session,
                caregiver_id=caregiver_id,
                crisis_session_id=crisis_session_id,
            )
            if await session.get(DebriefDraftRecord, crisis_session_id) is None:
                raise HTTPException(status_code=409, detail="Start the debrief first.")
        language = request.headers.get("x-audio-language")
        if language is not None and not re.fullmatch(r"[A-Za-z-]{2,32}", language):
            raise HTTPException(status_code=400, detail="Audio language code is invalid.")
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > 16 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Audio exceeds the 16 MB limit.")
            except ValueError as error:
                raise HTTPException(status_code=400, detail="Content length is invalid.") from error
        audio = await request.body()
        if not audio or len(audio) > 16 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio must be between 1 byte and 16 MB.")
        result = await asyncio.to_thread(
            transcription.transcribe,
            audio,
            language=language,
        )
        return {
            "field": field.value,
            "status": result.status,
            "text": result.text,
            "quick_replies": list(result.quick_replies),
            "failure_code": result.failure_code,
            "ai_disclosure": AI_DISCLOSURE,
        }

    @router.post("/{crisis_session_id}/confirm")
    async def confirm_debrief(
        crisis_session_id: UUID,
        body: ConfirmRequest,
        request: Request,
    ) -> dict[str, str]:
        caregiver_id = await authenticate(request)
        await verify_csrf(request)
        async with sessions() as session, session.begin():
            await owned_session(
                session,
                caregiver_id=caregiver_id,
                crisis_session_id=crisis_session_id,
            )
            record = await session.get(DebriefDraftRecord, crisis_session_id)
            if record is None:
                raise HTTPException(status_code=409, detail="Start the debrief first.")
            draft = load_draft(record)
            try:
                incident: ConfirmedIncident = await collector.confirm(
                    session,
                    draft,
                    duration_minutes=body.duration_minutes,
                    confirmed_at=datetime.now(timezone.utc),
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            await session.delete(record)
        return {
            "status": "saved",
            "incident_id": str(incident.id),
            "ai_disclosure": AI_DISCLOSURE,
        }

    return router


def _stored_as_utc(value: datetime | None) -> datetime:
    if value is None:
        raise ValueError("A resolved crisis session timestamp is required.")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
