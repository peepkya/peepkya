from __future__ import annotations

from typing import Final
from uuid import UUID

from src.core.config import Settings


_ALLOWED_CHECKPOINT_FIELDS: Final = frozenset(
    {
        "session_id",
        "caregiver_id",
        "recipient_id",
        "mode",
        "risk_level",
        "turn_count",
    }
)
_ALLOWED_MODES: Final = frozenset({"active_crisis", "debrief"})
_ALLOWED_RISK_LEVELS: Final = frozenset({"low", "moderate", "critical", "uncertain"})


class UnsafeCheckpointState(ValueError):
    """Raised when workflow state contains fields that must not be persisted."""


def sanitize_checkpoint_state(state: dict[str, object]) -> dict[str, str | int]:
    unexpected = set(state) - _ALLOWED_CHECKPOINT_FIELDS
    if unexpected:
        raise UnsafeCheckpointState(
            "Checkpoint state contains disallowed fields: "
            + ", ".join(sorted(unexpected))
        )

    sanitized: dict[str, str | int] = {}
    for key in ("session_id", "caregiver_id", "recipient_id"):
        value = state.get(key)
        if value is not None:
            if not isinstance(value, str):
                raise UnsafeCheckpointState(f"{key} must be a UUID string.")
            try:
                sanitized[key] = str(UUID(value))
            except ValueError as error:
                raise UnsafeCheckpointState(f"{key} must be a UUID string.") from error

    mode = state.get("mode")
    if mode is not None:
        if not isinstance(mode, str) or mode not in _ALLOWED_MODES:
            raise UnsafeCheckpointState("Workflow mode is not an allowed value.")
        sanitized["mode"] = mode

    risk_level = state.get("risk_level")
    if risk_level is not None:
        if not isinstance(risk_level, str) or risk_level not in _ALLOWED_RISK_LEVELS:
            raise UnsafeCheckpointState("Risk level is not an allowed value.")
        sanitized["risk_level"] = risk_level

    turn_count = state.get("turn_count")
    if turn_count is not None:
        if isinstance(turn_count, bool) or not isinstance(turn_count, int) or turn_count < 0:
            raise UnsafeCheckpointState("Turn count must be a non-negative integer.")
        sanitized["turn_count"] = turn_count
    return sanitized


def postgres_checkpoint_dsn(settings: Settings) -> str:
    if not settings.database_url:
        raise ValueError("DATABASE_URL must be configured for PostgreSQL checkpointing.")
    if not settings.database_url.startswith(("postgresql://", "postgresql+asyncpg://")):
        raise ValueError("LangGraph PostgreSQL checkpoints require a PostgreSQL URL.")
    return settings.database_url.replace(
        "postgresql+asyncpg://",
        "postgresql://",
        1,
    )


def create_postgres_checkpointer(settings: Settings):
    """Return LangGraph's async saver; caller owns its async context manager."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    return AsyncPostgresSaver.from_conn_string(postgres_checkpoint_dsn(settings))
