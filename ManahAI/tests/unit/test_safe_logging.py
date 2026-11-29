import logging

import pytest

from src.core.logging import log_event


class RecordingLogger(logging.Logger):
    def __init__(self) -> None:
        super().__init__("test")
        self.recorded: list[tuple[str, dict]] = []

    def log(self, level: int, msg: object, *args, **kwargs) -> None:
        self.recorded.append((str(msg), kwargs.get("extra", {})))


def test_logs_only_allowlisted_stable_metadata() -> None:
    logger = RecordingLogger()
    log_event(
        logger,
        level=logging.INFO,
        event="channel.delivery",
        fields={"channel": "whatsapp", "outcome": "accepted", "duration_ms": 42},
    )

    assert logger.recorded == [
        (
            "channel.delivery",
            {
                "safe_fields": {
                    "channel": "whatsapp",
                    "outcome": "accepted",
                    "duration_ms": 42,
                }
            },
        )
    ]


def test_rejects_message_text_as_log_field() -> None:
    with pytest.raises(ValueError, match="not allowed"):
        log_event(
            RecordingLogger(),
            level=logging.INFO,
            event="message.received",
            fields={"message_body": "private crisis text"},
        )


def test_rejects_freeform_pii_in_allowlisted_string_field() -> None:
    with pytest.raises(ValueError, match="safe stable code"):
        log_event(
            RecordingLogger(),
            level=logging.INFO,
            event="message.received",
            fields={"event_id": "person@example.org"},
        )
