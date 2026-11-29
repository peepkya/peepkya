from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.security import FieldEncryptor
from src.models.db import OutboxRecord, OutboxStatus


class OutboxError(Exception):
    """Raised when durable work cannot be safely queued or transitioned."""


class OutboxService:
    def __init__(self, encryptor: FieldEncryptor) -> None:
        self._encryptor = encryptor

    async def enqueue(
        self,
        session: AsyncSession,
        *,
        idempotency_key: str,
        event_type: str,
        payload: dict[str, object],
        due_at: datetime,
    ) -> UUID:
        if not idempotency_key.strip() or not event_type.strip():
            raise ValueError("Outbox idempotency key and event type are required.")
        if due_at.tzinfo is None or due_at.utcoffset() is None:
            raise ValueError("Outbox due time must be timezone-aware.")

        existing = await session.scalar(
            select(OutboxRecord).where(OutboxRecord.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing.id

        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        record = OutboxRecord(
            id=uuid4(),
            idempotency_key=idempotency_key,
            event_type=event_type,
            encrypted_payload=self._encryptor.encrypt(serialized).encode("ascii"),
            due_at=due_at.astimezone(timezone.utc),
            status=OutboxStatus.PENDING,
            attempts=0,
        )
        session.add(record)
        await session.flush()
        return record.id

    async def claim_due(
        self,
        session: AsyncSession,
        *,
        now: datetime,
        limit: int = 20,
        lease_timeout_seconds: int = 300,
    ) -> list[OutboxRecord]:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Claim time must be timezone-aware.")
        if limit < 1:
            raise ValueError("Claim limit must be positive.")
        if lease_timeout_seconds < 1:
            raise ValueError("Claim lease must be positive.")
        current_time = now.astimezone(timezone.utc)
        statement = (
            select(OutboxRecord)
            .where(
                OutboxRecord.due_at <= now.astimezone(timezone.utc),
                or_(
                    OutboxRecord.status == OutboxStatus.PENDING,
                    (
                        (OutboxRecord.status == OutboxStatus.CLAIMED)
                        & (
                            OutboxRecord.claimed_at
                            <= current_time
                            - timedelta(seconds=lease_timeout_seconds)
                        )
                    ),
                ),
            )
            .order_by(OutboxRecord.due_at, OutboxRecord.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        records = list((await session.scalars(statement)).all())
        claimed_at = now.astimezone(timezone.utc)
        for record in records:
            record.status = OutboxStatus.CLAIMED
            record.claimed_at = claimed_at
            record.attempts += 1
        await session.flush()
        return records

    def decrypt_payload(self, record: OutboxRecord) -> dict[str, object]:
        plaintext = self._encryptor.decrypt(record.encrypted_payload.decode("ascii"))
        value = json.loads(plaintext)
        if not isinstance(value, dict):
            raise OutboxError("Outbox payload must be a JSON object.")
        return value

    async def mark_sent(
        self,
        session: AsyncSession,
        record: OutboxRecord,
        *,
        now: datetime,
    ) -> None:
        self._require_claimed(record)
        record.status = OutboxStatus.SENT
        record.completed_at = _aware_utc(now)
        record.last_error_code = None
        await session.flush()

    async def mark_failed(
        self,
        session: AsyncSession,
        record: OutboxRecord,
        *,
        error_code: str,
    ) -> None:
        self._require_claimed(record)
        if not error_code.strip() or len(error_code) > 100:
            raise ValueError("A short, non-sensitive failure code is required.")
        record.status = OutboxStatus.FAILED
        record.last_error_code = error_code
        await session.flush()

    async def mark_cancelled(
        self,
        session: AsyncSession,
        record: OutboxRecord,
        *,
        error_code: str,
    ) -> None:
        self._require_claimed(record)
        if not error_code.strip() or len(error_code) > 100:
            raise ValueError("A short, non-sensitive cancellation code is required.")
        record.status = OutboxStatus.CANCELLED
        record.last_error_code = error_code
        await session.flush()

    @staticmethod
    def _require_claimed(record: OutboxRecord) -> None:
        if record.status is not OutboxStatus.CLAIMED:
            raise OutboxError("Only claimed outbox items can be completed.")


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware.")
    return value.astimezone(timezone.utc)
