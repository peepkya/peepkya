from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.channels.base import DeliveryStatus
from src.models.db import (
    CrisisSessionRecord,
    OutboxRecord,
)
from src.services.outbox import OutboxService


class DebriefPromptSender(Protocol):
    async def send(
        self,
        *,
        session_id: UUID,
        idempotency_key: str,
    ) -> DeliveryStatus:
        """Send a prompt using provider-level idempotency where supported."""


class DebriefScheduler:
    def __init__(self, outbox: OutboxService) -> None:
        self._outbox = outbox

    async def mark_resolved(
        self,
        session: AsyncSession,
        *,
        crisis_session_id: UUID,
        resolved_at: datetime,
    ) -> UUID:
        resolved_at = _as_utc(resolved_at)
        crisis_session = await session.scalar(
            select(CrisisSessionRecord)
            .where(CrisisSessionRecord.id == crisis_session_id)
            .with_for_update()
        )
        if crisis_session is None:
            raise ValueError("Crisis session does not exist.")
        if crisis_session.resolved_at is not None:
            resolved_at = _stored_as_utc(crisis_session.resolved_at)
        else:
            crisis_session.status = "resolved"
            crisis_session.resolved_at = resolved_at
        return await self._outbox.enqueue(
            session,
            idempotency_key=f"debrief-prompt:{crisis_session_id}",
            event_type="debrief_prompt",
            payload={"session_id": str(crisis_session_id)},
            due_at=resolved_at + timedelta(hours=2),
        )

    async def initiate(
        self,
        session: AsyncSession,
        *,
        crisis_session_id: UUID,
        initiated_at: datetime,
    ) -> bool:
        initiated_at = _as_utc(initiated_at)
        crisis_session = await session.scalar(
            select(CrisisSessionRecord)
            .where(CrisisSessionRecord.id == crisis_session_id)
            .with_for_update()
        )
        if crisis_session is None or crisis_session.resolved_at is None:
            raise ValueError("A resolved crisis session is required.")
        if crisis_session.debrief_started_at is not None:
            return False
        crisis_session.debrief_started_at = initiated_at
        return True


class DebriefPromptWorker:
    def __init__(
        self,
        *,
        outbox: OutboxService,
        sender: DebriefPromptSender,
        sessions: async_sessionmaker[AsyncSession],
    ) -> None:
        self._outbox = outbox
        self._sender = sender
        self._sessions = sessions

    async def run_due(self, *, now: datetime, limit: int = 20) -> int:
        now = _as_utc(now)
        async with self._sessions() as session, session.begin():
            records = await self._outbox.claim_due(
                session,
                now=now,
                limit=limit,
            )
            claimed = [
                (record.id, record.idempotency_key, self._outbox.decrypt_payload(record))
                for record in records
            ]

        for record_id, idempotency_key, payload in claimed:
            session_id = _parse_session_id(payload)
            async with self._sessions() as session:
                crisis_session = await session.get(CrisisSessionRecord, session_id)
            if crisis_session is None:
                await self._complete_failed(record_id, "session_not_found")
                continue
            if crisis_session.resolved_at is None or crisis_session.debrief_started_at is not None:
                await self._complete_cancelled(record_id, "prompt_no_longer_needed")
                continue

            status = await self._sender.send(
                session_id=session_id,
                idempotency_key=idempotency_key,
            )
            if status in {DeliveryStatus.DELIVERED, DeliveryStatus.QUEUED}:
                await self._complete_sent(record_id, now)
            else:
                await self._complete_failed(record_id, "prompt_delivery_failed")
        return len(claimed)

    async def _complete_sent(self, record_id: UUID, now: datetime) -> None:
        async with self._sessions() as session, session.begin():
            record = await session.get(OutboxRecord, record_id)
            if record is None:
                raise RuntimeError("Claimed outbox record disappeared.")
            await self._outbox.mark_sent(session, record, now=now)

    async def _complete_failed(self, record_id: UUID, error_code: str) -> None:
        async with self._sessions() as session, session.begin():
            record = await session.get(OutboxRecord, record_id)
            if record is None:
                raise RuntimeError("Claimed outbox record disappeared.")
            await self._outbox.mark_failed(
                session,
                record,
                error_code=error_code,
            )

    async def _complete_cancelled(self, record_id: UUID, error_code: str) -> None:
        async with self._sessions() as session, session.begin():
            record = await session.get(OutboxRecord, record_id)
            if record is None:
                raise RuntimeError("Claimed outbox record disappeared.")
            await self._outbox.mark_cancelled(
                session,
                record,
                error_code=error_code,
            )


def _parse_session_id(payload: dict[str, object]) -> UUID:
    value = payload.get("session_id")
    if not isinstance(value, str):
        raise ValueError("Debrief outbox payload is missing its session ID.")
    return UUID(value)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Debrief scheduler timestamps must include a timezone.")
    return value.astimezone(timezone.utc)


def _stored_as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
