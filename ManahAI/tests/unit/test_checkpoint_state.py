from uuid import uuid4

import pytest

from src.agents.state import (
    UnsafeCheckpointState,
    postgres_checkpoint_dsn,
    sanitize_checkpoint_state,
)
from src.core.config import Settings


def test_sanitized_checkpoint_only_keeps_opaque_ids_and_route_state() -> None:
    session_id = str(uuid4())
    state = sanitize_checkpoint_state(
        {
            "session_id": session_id,
            "caregiver_id": str(uuid4()),
            "recipient_id": str(uuid4()),
            "mode": "active_crisis",
            "risk_level": "low",
            "turn_count": 2,
        }
    )

    assert state["session_id"] == session_id
    assert state["mode"] == "active_crisis"
    assert "raw_input" not in state


@pytest.mark.parametrize(
    "state",
    [
        {"raw_input": "private text"},
        {"audio": "private media"},
        {"crisis_plan_context": "private plan"},
        {"phone_number": "+19990000000"},
        {"mode": "unknown"},
        {"turn_count": -1},
    ],
)
def test_sensitive_or_invalid_checkpoint_values_are_rejected(state) -> None:
    with pytest.raises(UnsafeCheckpointState):
        sanitize_checkpoint_state(state)


def test_checkpoint_backend_rejects_non_postgresql_database() -> None:
    settings = Settings.from_environment(
        {
            "APP_ENV": "test",
            "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
        }
    )

    with pytest.raises(ValueError, match="require a PostgreSQL URL"):
        postgres_checkpoint_dsn(settings)
