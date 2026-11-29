from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import re
from typing import Protocol
from uuid import UUID

from src.agents.crisis_flow import CrisisFlow, CrisisResponse
from src.agents.safety_guard import AssessmentStatus, SafetyGuard
from src.models.crisis import CrisisPlan
from src.services.incidents import ConfirmedIncident, IncidentRecordService


class DebriefField(str, Enum):
    DURATION = "duration"
    SUSPECTED_TRIGGER = "suspected_trigger"
    WHAT_HELPED = "what_helped"


class DebriefStatus(str, Enum):
    COLLECTING = "collecting"
    READY_TO_CONFIRM = "ready_to_confirm"
    SAVED = "saved"
    ESCALATED = "escalated"
    NEEDS_SAFETY_CHECK = "needs_safety_check"


@dataclass(frozen=True)
class DebriefUpdate:
    status: DebriefStatus
    prompt: str
    escalation: CrisisResponse | None = None
    incident: ConfirmedIncident | None = None


class DebriefContextResolver(Protocol):
    def get_context(self, session_id: UUID) -> tuple[str, CrisisPlan | None]:
        """Return the configured region and current caregiver-confirmed plan."""


@dataclass
class DebriefDraft:
    session_id: UUID
    recipient_id: UUID
    occurred_at: datetime
    answers: dict[DebriefField, str] = field(default_factory=dict)
    skipped: set[DebriefField] = field(default_factory=set)
    interrupted: bool = False


class DebriefCollector:
    QUESTIONS = {
        DebriefField.DURATION: "About how long did the episode last?",
        DebriefField.SUSPECTED_TRIGGER: "What do you think may have triggered it?",
        DebriefField.WHAT_HELPED: "What seemed to help?",
    }

    def __init__(
        self,
        *,
        safety_guard: SafetyGuard,
        crisis_flow: CrisisFlow,
        incident_records: IncidentRecordService,
    ) -> None:
        self._safety_guard = safety_guard
        self._crisis_flow = crisis_flow
        self._incident_records = incident_records

    def start(
        self,
        *,
        session_id: UUID,
        recipient_id: UUID,
        resolved_at: datetime | None,
        occurred_at: datetime,
    ) -> DebriefDraft:
        if resolved_at is None:
            raise ValueError("A crisis session must be marked resolved before debrief.")
        _require_aware(resolved_at)
        _require_aware(occurred_at)
        return DebriefDraft(
            session_id=session_id,
            recipient_id=recipient_id,
            occurred_at=occurred_at,
        )

    def update(
        self,
        draft: DebriefDraft,
        *,
        field: DebriefField,
        answer: str,
        region: str,
        plan: CrisisPlan | None,
    ) -> DebriefUpdate:
        if draft.interrupted:
            raise ValueError("This debrief was interrupted by a safety escalation.")
        assessment = self._safety_guard.assess(answer)
        if assessment.status is AssessmentStatus.DETECTED:
            draft.interrupted = True
            crisis_response = self._crisis_flow.handle_assessment(
                assessment,
                region=region,
                plan=plan,
            )
            return DebriefUpdate(
                DebriefStatus.ESCALATED,
                crisis_response.text,
                escalation=crisis_response,
            )
        if assessment.status is AssessmentStatus.UNCERTAIN and not _is_structured_duration(
            field,
            answer,
        ):
            return DebriefUpdate(
                DebriefStatus.NEEDS_SAFETY_CHECK,
                "Are you and your loved one physically safe right now?",
            )
        if not answer.strip() or len(answer) > 2000:
            raise ValueError("Debrief answer must contain between 1 and 2000 characters.")
        draft.answers[field] = answer.strip()
        draft.skipped.discard(field)
        status = self.status(draft)
        return DebriefUpdate(status, self.next_prompt(draft))

    def skip(self, draft: DebriefDraft, field: DebriefField) -> DebriefUpdate:
        if draft.interrupted:
            raise ValueError("This debrief was interrupted by a safety escalation.")
        draft.answers.pop(field, None)
        draft.skipped.add(field)
        return DebriefUpdate(self.status(draft), self.next_prompt(draft))

    def status(self, draft: DebriefDraft) -> DebriefStatus:
        completed = set(draft.answers) | draft.skipped
        if completed == set(DebriefField):
            return DebriefStatus.READY_TO_CONFIRM
        return DebriefStatus.COLLECTING

    def next_prompt(self, draft: DebriefDraft) -> str:
        for field in DebriefField:
            if field not in draft.answers and field not in draft.skipped:
                return self.QUESTIONS[field]
        return "Review your answers, then confirm to save this incident."

    async def confirm(
        self,
        session,
        draft: DebriefDraft,
        *,
        duration_minutes: int | None,
        confirmed_at: datetime,
    ) -> ConfirmedIncident:
        if draft.interrupted:
            raise ValueError("An interrupted debrief cannot be saved.")
        if self.status(draft) is not DebriefStatus.READY_TO_CONFIRM:
            raise ValueError("Review or skip each debrief item before confirming.")
        if duration_minutes is None and DebriefField.DURATION in draft.answers:
            duration_minutes = _parse_duration(draft.answers[DebriefField.DURATION])
        return await self._incident_records.save_confirmed(
            session,
            recipient_id=draft.recipient_id,
            crisis_session_id=draft.session_id,
            duration_minutes=duration_minutes,
            suspected_trigger=draft.answers.get(DebriefField.SUSPECTED_TRIGGER),
            effective_action=draft.answers.get(DebriefField.WHAT_HELPED),
            occurred_at=draft.occurred_at,
            confirmed_at=confirmed_at,
        )


def _parse_duration(answer: str) -> int | None:
    match = re.fullmatch(r"\s*(\d{1,4})\s*(?:m|min|minutes?)?\s*", answer, re.IGNORECASE)
    if not match:
        raise ValueError("Enter episode duration as a number of minutes.")
    return int(match.group(1))


def _is_structured_duration(field: DebriefField, answer: str) -> bool:
    return field is DebriefField.DURATION and bool(
        re.fullmatch(
            r"\s*\d{1,4}\s*(?:m|min|minutes?)\s*",
            answer,
            re.IGNORECASE,
        )
    )


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Debrief timestamps must include a timezone.")
