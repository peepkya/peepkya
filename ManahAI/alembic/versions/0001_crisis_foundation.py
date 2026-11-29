"""Create caregiver, crisis, event, and durable-work tables.

Revision ID: 0001_crisis_foundation
Revises:
"""
from alembic import op

from src.core.database import Base
from src.models import db  # noqa: F401


revision = "0001_crisis_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    table_names = (
        "caregivers",
        "care_recipients",
        "crisis_plans",
        "verified_helplines",
        "crisis_sessions",
        "inbound_events",
        "outbox",
        "coordinator_contacts",
        "consent_approvals",
    )
    Base.metadata.create_all(
        bind=op.get_bind(),
        tables=[Base.metadata.tables[name] for name in table_names],
    )


def downgrade() -> None:
    table_names = (
        "consent_approvals",
        "coordinator_contacts",
        "outbox",
        "inbound_events",
        "crisis_sessions",
        "verified_helplines",
        "crisis_plans",
        "care_recipients",
        "caregivers",
    )
    Base.metadata.drop_all(
        bind=op.get_bind(),
        tables=[Base.metadata.tables[name] for name in table_names],
    )
