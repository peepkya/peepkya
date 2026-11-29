from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from src.agents.crisis_flow import CrisisFlow, CrisisResponse
from src.models.crisis import CrisisPlan


@dataclass(frozen=True)
class CaregiverCrisisContext:
    region: str
    plan: CrisisPlan | None


class CaregiverContextResolver(Protocol):
    def resolve(self, caregiver_id: UUID) -> CaregiverCrisisContext:
        """Load the caregiver's configured region and caregiver-confirmed plan."""


class CrisisRequestHandler(Protocol):
    def handle(self, *, caregiver_id: UUID, message: str) -> CrisisResponse:
        """Run safety assessment and return the safe response."""


class CrisisFlowRequestHandler:
    def __init__(
        self,
        *,
        flow: CrisisFlow,
        context_resolver: CaregiverContextResolver,
    ) -> None:
        self._flow = flow
        self._context_resolver = context_resolver

    def handle(self, *, caregiver_id: UUID, message: str) -> CrisisResponse:
        context = self._context_resolver.resolve(caregiver_id)
        if not context.region.strip():
            raise ValueError("Caregiver region must be configured before crisis support.")
        return self._flow.handle(
            message,
            region=context.region,
            plan=context.plan,
        )
