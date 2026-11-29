"""Persist encrypted caregiver debrief drafts.

Revision ID: 0003_debrief_drafts
Revises: 0002_incident_records
"""
from alembic import op

from src.models.db import DebriefDraftRecord


revision = "0003_debrief_drafts"
down_revision = "0002_incident_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    DebriefDraftRecord.__table__.create(bind=op.get_bind())


def downgrade() -> None:
    DebriefDraftRecord.__table__.drop(bind=op.get_bind())
