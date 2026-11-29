"""Add caregiver-confirmed incident records.

Revision ID: 0002_incident_records
Revises: 0001_crisis_foundation
"""
from alembic import op

from src.models.db import IncidentRecord


revision = "0002_incident_records"
down_revision = "0001_crisis_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    IncidentRecord.__table__.create(bind=op.get_bind())


def downgrade() -> None:
    IncidentRecord.__table__.drop(bind=op.get_bind())
