from datetime import datetime, timedelta, timezone
from uuid import uuid4

from src.services.incident_summary import IncidentSummaryService
from src.services.incidents import ConfirmedIncident
from src.services.report_export import render_plain_text


def _incident(*, occurred_at: datetime, trigger: str | None) -> ConfirmedIncident:
    return ConfirmedIncident(
        id=uuid4(),
        recipient_id=uuid4(),
        crisis_session_id=uuid4(),
        duration_minutes=12,
        suspected_trigger=trigger,
        effective_action="Quiet company helped",
        occurred_at=occurred_at,
        confirmed_at=occurred_at,
    )


def test_summary_is_chronological_and_insight_requires_three_recent_incidents() -> None:
    now = datetime.now(timezone.utc)
    incidents = (
        _incident(occurred_at=now - timedelta(days=4), trigger="Missed sleep"),
        _incident(occurred_at=now - timedelta(days=2), trigger="Missed sleep"),
        _incident(occurred_at=now - timedelta(days=1), trigger="Noise"),
        _incident(occurred_at=now - timedelta(days=40), trigger="Missed sleep"),
    )

    summary = IncidentSummaryService().create(incidents, now=now)

    assert tuple(item.occurred_at for item in summary.incidents) == tuple(
        sorted(item.occurred_at for item in incidents)
    )
    assert len(summary.patterns) == 1
    assert summary.patterns[0].incident_count == 2
    assert summary.patterns[0].period_days == 30


def test_summary_suppresses_patterns_with_fewer_than_three_recent_records() -> None:
    now = datetime.now(timezone.utc)
    incidents = (
        _incident(occurred_at=now - timedelta(days=2), trigger="Missed sleep"),
        _incident(occurred_at=now - timedelta(days=1), trigger="Missed sleep"),
        _incident(occurred_at=now - timedelta(days=40), trigger="Missed sleep"),
    )

    summary = IncidentSummaryService().create(incidents, now=now)

    assert summary.patterns == ()


def test_text_export_uses_caregiver_reported_wording_and_no_causal_claims() -> None:
    now = datetime.now(timezone.utc)
    incidents = tuple(
        _incident(
            occurred_at=now - timedelta(days=day),
            trigger="Poor sleep",
        )
        for day in (3, 2, 1)
    )
    text = render_plain_text(IncidentSummaryService().create(incidents, now=now))

    assert text.index((now - timedelta(days=3)).isoformat()[:10]) < text.index(
        (now - timedelta(days=1)).isoformat()[:10]
    )
    assert "Caregiver-reported suspected trigger" in text
    assert "3 incidents within 30 days" in text
    assert "does not establish a cause" in text
    assert "diagnosis" in text
