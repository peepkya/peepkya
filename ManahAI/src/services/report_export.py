from __future__ import annotations

from datetime import timezone

from src.services.incident_summary import IncidentSummary


def render_plain_text(summary: IncidentSummary) -> str:
    lines = [
        "Caregiver-reported incident summary",
        "This summary is for discussion with a clinician. It is not a diagnosis or treatment advice.",
        f"Generated: {summary.generated_at.astimezone(timezone.utc).isoformat()}",
        "",
    ]
    if not summary.incidents:
        lines.append("No confirmed incidents are recorded for this care recipient.")
    for index, incident in enumerate(summary.incidents, start=1):
        lines.extend(
            [
                f"{index}. {incident.occurred_at.astimezone(timezone.utc).isoformat()}",
                (
                    f"   Duration: {incident.duration_minutes} minutes"
                    if incident.duration_minutes is not None
                    else "   Duration: not recorded"
                ),
                (
                    f"   Caregiver-reported suspected trigger: {incident.suspected_trigger}"
                    if incident.suspected_trigger
                    else "   Caregiver-reported suspected trigger: not recorded"
                ),
                (
                    f"   Caregiver-reported what helped: {incident.effective_action}"
                    if incident.effective_action
                    else "   Caregiver-reported what helped: not recorded"
                ),
            ]
        )
    if summary.patterns:
        lines.extend(["", "Possible recurring caregiver-reported observations:"])
        for insight in summary.patterns:
            lines.append(
                f"- “{insight.observation}” was reported in {insight.incident_count} incidents "
                f"within {insight.period_days} days. This does not establish a cause."
            )
    return "\n".join(lines) + "\n"
