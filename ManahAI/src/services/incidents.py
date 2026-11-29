from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.security import FieldEncryptor
from src.models.db import IncidentRecord


@dataclass(frozen=True)
class ConfirmedIncident:
    id: uuid.UUID
    recipient_id: uuid.UUID
    crisis_session_id: uuid.UUID
    duration_minutes: int | None
    suspected_trigger: str | None
    effective_action: str | None
    occurred_at: datetime
    confirmed_at: datetime


class IncidentRecordService:
    def __init__(self, encryptor: FieldEncryptor) -> None:
        self._encryptor = encryptor

    async def save_confirmed(
        self,
        session: AsyncSession,
        *,
        recipient_id: uuid.UUID,
        crisis_session_id: uuid.UUID,
        duration_minutes: int | None,
        suspected_trigger: str | None,
        effective_action: str | None,
        occurred_at: datetime,
        confirmed_at: datetime,
    ) -> ConfirmedIncident:
        if duration_minutes is not None and not 0 <= duration_minutes <= 7 * 24 * 60:
            raise ValueError("Duration must be between zero and seven days.")
        occurred_at = _as_utc(occurred_at)
        confirmed_at = _as_utc(confirmed_at)
        record = IncidentRecord(
            id=uuid.uuid4(),
            recipient_id=recipient_id,
            crisis_session_id=crisis_session_id,
            duration_minutes=duration_minutes,
            encrypted_suspected_trigger=self._encrypt(suspected_trigger),
            encrypted_effective_action=self._encrypt(effective_action),
            occurred_at=occurred_at,
            confirmed_at=confirmed_at,
        )
        session.add(record)
        await session.flush()
        return self._to_domain(record)

    async def list_confirmed(
        self,
        session: AsyncSession,
        *,
        recipient_id: uuid.UUID,
    ) -> tuple[ConfirmedIncident, ...]:
        records = await session.scalars(
            select(IncidentRecord)
            .where(IncidentRecord.recipient_id == recipient_id)
            .order_by(IncidentRecord.occurred_at, IncidentRecord.id)
        )
        return tuple(self._to_domain(record) for record in records)

    def _to_domain(self, record: IncidentRecord) -> ConfirmedIncident:
        return ConfirmedIncident(
            id=record.id,
            recipient_id=record.recipient_id,
            crisis_session_id=record.crisis_session_id,
            duration_minutes=record.duration_minutes,
            suspected_trigger=self._decrypt(record.encrypted_suspected_trigger),
            effective_action=self._decrypt(record.encrypted_effective_action),
            occurred_at=_stored_as_utc(record.occurred_at),
            confirmed_at=_stored_as_utc(record.confirmed_at),
        )

    def _encrypt(self, value: str | None) -> bytes | None:
        if value is None:
            return None
        if len(value) > 2000:
            raise ValueError("Incident detail is too long.")
        return self._encryptor.encrypt(value).encode("ascii")

    def _decrypt(self, value: bytes | None) -> str | None:
        if value is None:
            return None
        return self._encryptor.decrypt(value.decode("ascii"))


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Incident timestamps must include a timezone.")
    return value.astimezone(timezone.utc)


def _stored_as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
