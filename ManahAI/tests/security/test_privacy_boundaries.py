import logging

import pytest

from src.agents.state import UnsafeCheckpointState, sanitize_checkpoint_state
from src.core.logging import log_event
from src.core.privacy import mask_pii, redact_for_external_llm


class RecordingLogger(logging.Logger):
    def __init__(self) -> None:
        super().__init__("privacy-boundary")
        self.records = []

    def log(self, level: int, msg: object, *args, **kwargs) -> None:
        self.records.append((str(msg), kwargs.get("extra", {})))


class PiiRedactor:
    def redact(self, text: str) -> str:
        return mask_pii(text)


def test_pii_is_masked_before_external_llm_context_is_built() -> None:
    raw = "Call +1 (555) 010-2345 or email caregiver@example.org for help."

    sanitized = redact_for_external_llm(raw, PiiRedactor())

    assert "+1 (555) 010-2345" not in sanitized
    assert "caregiver@example.org" not in sanitized
    assert "[REDACTED_PHONE]" in sanitized
    assert "[REDACTED_EMAIL]" in sanitized


def test_checkpoint_rejects_transcript_and_raw_audio_fields() -> None:
    with pytest.raises(UnsafeCheckpointState):
        sanitize_checkpoint_state(
            {
                "session_id": "ec3e653e-dc84-499a-b672-28e520471a17",
                "raw_input": "private transcript",
            }
        )


def test_logs_reject_message_text_and_only_emit_allowlisted_metadata() -> None:
    logger = RecordingLogger()
    with pytest.raises(ValueError):
        log_event(
            logger,
            level=logging.INFO,
            event="crisis.input",
            fields={"message_body": "private transcript"},
        )
    assert logger.records == []
