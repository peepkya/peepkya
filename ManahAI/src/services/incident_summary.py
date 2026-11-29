from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from src.services.incidents import ConfirmedIncident


@dataclass(frozen=True)
class PatternInsight:
    observation: str
    incident_count: int
    period_days: int


@dataclass(frozen=True)
class IncidentSummary:
    generated_at: datetime
    incidents: tuple[ConfirmedIncident, ...]
    patterns: tuple[PatternInsight, ...]


class IncidentSummaryService:
    MIN_PATTERN_INCIDENTS = 3
    PATTERN_WINDOW = timedelta(days=30)

    def create(
        self,
        incidents: tuple[ConfirmedIncident, ...],
        *,
        now: datetime,
    ) -> IncidentSummary:
        now_utc = _as_utc(now)
        chronological = tuple(
            sorted(incidents, key=lambda incident: incident.occurred_at)
        )
        recent = tuple(
            incident
            for incident in chronological
            if now_utc - self.PATTERN_WINDOW
            <= _as_utc(incident.occurred_at)
            <= now_utc
        )
        patterns: tuple[PatternInsight, ...] = ()
        if len(recent) >= self.MIN_PATTERN_INCIDENTS:
            trigger_counts = Counter(
                incident.suspected_trigger.strip().casefold()
                for incident in recent
                if incident.suspected_trigger and incident.suspected_trigger.strip()
            )
            labels: dict[str, str] = {}
            for incident in recent:
                if incident.suspected_trigger and incident.suspected_trigger.strip():
                    labels.setdefault(
                        incident.suspected_trigger.strip().casefold(),
                        incident.suspected_trigger.strip(),
                    )
            patterns = tuple(
                PatternInsight(
                    observation=labels[trigger],
                    incident_count=count,
                    period_days=30,
                )
                for trigger, count in sorted(
                    trigger_counts.items(),
                    key=lambda item: (-item[1], item[0]),
                )
                if count >= 2
            )
        return IncidentSummary(now_utc, chronological, patterns)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Summary timestamps must include a timezone.")
    return value.astimezone(timezone.utc)
