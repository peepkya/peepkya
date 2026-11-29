from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class OutboxStatus(str, Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CaregiverRecord(Base):
    __tablename__ = "caregivers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    encrypted_phone: Mapped[bytes] = mapped_column(LargeBinary)
    preferred_language: Mapped[str] = mapped_column(String(32), default="en")
    region_code: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    recipients: Mapped[list[CareRecipientRecord]] = relationship(
        back_populates="caregiver",
        cascade="all, delete-orphan",
    )


class CareRecipientRecord(Base):
    __tablename__ = "care_recipients"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    caregiver_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("caregivers.id", ondelete="CASCADE"),
        index=True,
    )
    encrypted_alias: Mapped[bytes] = mapped_column(LargeBinary)
    encrypted_preferred_hospital: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    caregiver: Mapped[CaregiverRecord] = relationship(back_populates="recipients")
    crisis_plan: Mapped[CrisisPlanRecord | None] = relationship(
        back_populates="recipient",
        cascade="all, delete-orphan",
        uselist=False,
    )
    sessions: Mapped[list[CrisisSessionRecord]] = relationship(
        back_populates="recipient",
        cascade="all, delete-orphan",
    )


class CrisisPlanRecord(Base):
    __tablename__ = "crisis_plans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("care_recipients.id", ondelete="CASCADE"),
        unique=True,
        index=True,
    )
    encrypted_triggers: Mapped[bytes] = mapped_column(LargeBinary)
    calming_strategies: Mapped[str] = mapped_column(Text)
    encrypted_emergency_contacts: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    recipient: Mapped[CareRecipientRecord] = relationship(back_populates="crisis_plan")


class VerifiedHelplineRecord(Base):
    __tablename__ = "verified_helplines"
    __table_args__ = (
        UniqueConstraint("region_code", "phone_number", name="uq_helpline_region_phone"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    region_code: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(160))
    phone_number: Mapped[str] = mapped_column(String(20))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str | None] = mapped_column(String(512))


class CrisisSessionRecord(Base):
    __tablename__ = "crisis_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("care_recipients.id", ondelete="CASCADE"),
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="active")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    debrief_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    recipient: Mapped[CareRecipientRecord] = relationship(back_populates="sessions")


class InboundEventRecord(Base):
    __tablename__ = "inbound_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(24))
    event_id: Mapped[str] = mapped_column(String(255))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        UniqueConstraint("channel", "event_id", name="uq_inbound_channel_event"),
    )


class OutboxRecord(Base):
    __tablename__ = "outbox"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_outbox_idempotency"),
        Index("ix_outbox_due_status", "status", "due_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    idempotency_key: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(100))
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[OutboxStatus] = mapped_column(
        SAEnum(OutboxStatus, native_enum=False),
        default=OutboxStatus.PENDING,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))


class CoordinatorContactRecord(Base):
    __tablename__ = "coordinator_contacts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    region_code: Mapped[str] = mapped_column(String(32), index=True)
    encrypted_destination: Mapped[bytes] = mapped_column(LargeBinary)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class IncidentRecord(Base):
    __tablename__ = "incident_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("care_recipients.id", ondelete="CASCADE"),
        index=True,
    )
    crisis_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("crisis_sessions.id", ondelete="CASCADE"),
        unique=True,
    )
    duration_minutes: Mapped[int | None] = mapped_column(Integer)
    encrypted_suspected_trigger: Mapped[bytes | None] = mapped_column(LargeBinary)
    encrypted_effective_action: Mapped[bytes | None] = mapped_column(LargeBinary)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DebriefDraftRecord(Base):
    __tablename__ = "debrief_drafts"

    crisis_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("crisis_sessions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

