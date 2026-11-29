from time import perf_counter

from src.agents.crisis_flow import CrisisFlow, DefaultCrisisCoach
from src.agents.safety_guard import KeywordSafetyClassifier, SafetyGuard
from src.models.crisis import CrisisPlan, Strategy
from src.services.coordinator_alerts import AlertOutcome
from src.services.crisis_resources import CrisisResourceDirectory


class NoOpCoordinator:
    def alert(self, *, region, categories):
        return AlertOutcome.NOT_CONFIGURED


def test_deterministic_first_response_meets_three_seconds_and_fifty_word_limit() -> None:
    flow = CrisisFlow(
        safety_guard=SafetyGuard(KeywordSafetyClassifier()),
        resources=CrisisResourceDirectory([]),
        coordinator=NoOpCoordinator(),
        coach=DefaultCrisisCoach(),
    )
    started = perf_counter()

    response = flow.handle(
        "We are sitting safely together in the quiet room",
        region="IN-MH",
        plan=CrisisPlan(
            (
                Strategy.SPEAK_CALMLY,
                Strategy.REDUCE_STIMULATION,
                Strategy.GIVE_SPACE,
            )
        ),
    )

    elapsed_seconds = perf_counter() - started
    assert elapsed_seconds < 3.0
    assert len(response.steps) == 3
    assert len(response.text.split()) <= 50
