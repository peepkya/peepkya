from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.consent import ConsentApprovalRecord


class ApprovalError(Exception):
    """Raised when an external action lacks a valid, matching confirmation."""


class ActionApprovalService:
    def __init__(self, *, digest_key: bytes, ttl: timedelta = timedelta(minutes=10)) -> None:
        if len(digest_key) < 32:
            raise ValueError("Approval digest key must contain at least 32 bytes.")
        if ttl <= timedelta(0) or ttl > timedelta(hours=1):
            raise ValueError("Approval lifetime must be greater than zero and at most one hour.")
        self._digest_key = digest_key
        self._ttl = ttl

    async def request(
        self,
        session: AsyncSession,
        *,
        caregiver_id: uuid.UUID,
        recipient: str,
        exact_content: str,
        now: datetime,
    ) -> uuid.UUID:
        now_utc = _as_utc(now)
        if not recipient.strip() or not exact_content.strip():
            raise ValueError("Approval requires an exact recipient and message.")
        record = ConsentApprovalRecord(
            id=uuid.uuid4(),
            caregiver_id=caregiver_id,
            recipient_digest=self._digest(recipient),
            content_digest=self._digest(exact_content),
            created_at=now_utc,
            expires_at=now_utc + self._ttl,
        )
        session.add(record)
        await session.flush()
        return record.id

    async def confirm(
        self,
        session: AsyncSession,
        *,
        approval_id: uuid.UUID,
        caregiver_id: uuid.UUID,
        now: datetime,
    ) -> None:
        record = await session.scalar(
            select(ConsentApprovalRecord)
            .where(
                ConsentApprovalRecord.id == approval_id,
                ConsentApprovalRecord.caregiver_id == caregiver_id,
            )
            .with_for_update()
        )
        now_utc = _as_utc(now)
        if record is None or record.revoked_at is not None:
            raise ApprovalError("Approval is unavailable.")
        if _stored_as_utc(record.expires_at) <= now_utc:
            raise ApprovalError("Approval has expired.")
        if record.confirmed_at is not None or record.consumed_at is not None:
            raise ApprovalError("Approval can only be confirmed once.")
        record.confirmed_at = now_utc
        await session.flush()

    async def consume_for_send(
        self,
        session: AsyncSession,
        *,
        approval_id: uuid.UUID,
        caregiver_id: uuid.UUID,
        recipient: str,
        exact_content: str,
        now: datetime,
    ) -> None:
        record = await session.scalar(
            select(ConsentApprovalRecord)
            .where(
                ConsentApprovalRecord.id == approval_id,
                ConsentApprovalRecord.caregiver_id == caregiver_id,
            )
            .with_for_update()
        )
        now_utc = _as_utc(now)
        if record is None or record.revoked_at is not None:
            raise ApprovalError("A valid caregiver confirmation is required.")
        if record.confirmed_at is None or record.consumed_at is not None:
            raise ApprovalError("A valid caregiver confirmation is required.")
        if _stored_as_utc(record.expires_at) <= now_utc:
            raise ApprovalError("Approval has expired.")
        if not hmac.compare_digest(record.recipient_digest, self._digest(recipient)):
            raise ApprovalError("Confirmed recipient does not match.")
        if not hmac.compare_digest(record.content_digest, self._digest(exact_content)):
            raise ApprovalError("Confirmed content does not match.")
        record.consumed_at = now_utc
        await session.flush()

    def _digest(self, value: str) -> bytes:
        return hmac.new(
            self._digest_key,
            value.strip().encode("utf-8"),
            hashlib.sha256,
        ).digest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Approval timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc)


def _stored_as_utc(value: datetime) -> datetime:
    """Normalize timestamps read from dialects that drop timezone metadata."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
