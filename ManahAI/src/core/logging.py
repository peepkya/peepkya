from __future__ import annotations

import logging
import re
from collections.abc import Mapping


_ALLOWED_FIELDS = frozenset(
    {
        "event_id",
        "session_id",
        "channel",
        "outcome",
        "error_code",
        "duration_ms",
    }
)
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def log_event(
    logger: logging.Logger,
    *,
    level: int,
    event: str,
    fields: Mapping[str, str | int | float | bool] | None = None,
) -> None:
    if not _SAFE_CODE.fullmatch(event):
        raise ValueError("Log event must be a short stable code.")
    safe_fields: dict[str, str | int | float | bool] = {}
    for key, value in (fields or {}).items():
        if key not in _ALLOWED_FIELDS:
            raise ValueError(f"Log field is not allowed: {key}")
        if isinstance(value, str):
            if not _SAFE_CODE.fullmatch(value):
                raise ValueError(f"Log field is not a safe stable code: {key}")
        elif isinstance(value, float) and not (value >= 0 and value < float("inf")):
            raise ValueError(f"Log field must be finite and non-negative: {key}")
        elif key == "duration_ms" and isinstance(value, (int, float)) and value < 0:
            raise ValueError("Duration cannot be negative.")
        safe_fields[key] = value
    logger.log(level, event, extra={"safe_fields": safe_fields})
