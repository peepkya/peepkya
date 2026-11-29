from pathlib import Path

import pytest

from src.core.security import FieldEncryptor
from src.services.transcription import (
    AudioProcessingUnavailable,
    DecodedAudio,
    EncryptedAudioStager,
    TranscriptionService,
)


class FakeAudioProcessor:
    def __init__(
        self,
        *,
        duration: float = 30,
        transcript: str = "The episode lasted ten minutes.",
        fail: bool = False,
    ) -> None:
        self.duration = duration
        self.transcript = transcript
        self.fail = fail
        self.audio_received: bytes | None = None
        self.language: str | None = None

    def decode(self, audio: bytes) -> DecodedAudio:
        self.audio_received = audio
        if self.fail:
            raise AudioProcessingUnavailable("decoder offline")
        return DecodedAudio(samples=b"decoded", duration_seconds=self.duration)

    def transcribe(self, audio: DecodedAudio, *, language: str | None) -> str:
        self.language = language
        if self.fail:
            raise AudioProcessingUnavailable("recognizer offline")
        return self.transcript


def _service(tmp_path: Path, processor: FakeAudioProcessor) -> TranscriptionService:
    return TranscriptionService(
        processor=processor,
        stager=EncryptedAudioStager(
            encryptor=FieldEncryptor(
                "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
            ),
            parent_directory=tmp_path,
        ),
    )


@pytest.mark.parametrize("language", ["en", "hi"])
def test_transcribes_short_audio_and_deletes_encrypted_staging(
    tmp_path: Path,
    language: str,
) -> None:
    processor = FakeAudioProcessor()
    service = _service(tmp_path, processor)

    result = service.transcribe(b"fake audio bytes", language=language)

    assert result.status == "transcribed"
    assert result.text == "The episode lasted ten minutes."
    assert processor.audio_received == b"fake audio bytes"
    assert processor.language == language
    assert list(tmp_path.iterdir()) == []


def test_audio_over_sixty_seconds_falls_back_without_recognizing(tmp_path: Path) -> None:
    processor = FakeAudioProcessor(duration=60.1)
    service = _service(tmp_path, processor)

    result = service.transcribe(b"fake audio")

    assert result.status == "fallback"
    assert result.failure_code == "audio_duration_out_of_range"
    assert result.quick_replies == ("1 Panic", "2 Agitation", "3 Emergency")
    assert processor.language is None
    assert list(tmp_path.iterdir()) == []


def test_transcription_failure_offers_numbered_replies(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeAudioProcessor(fail=True))

    result = service.transcribe(b"fake audio")

    assert result.status == "fallback"
    assert result.failure_code == "transcription_unavailable"
    assert len(result.quick_replies) == 3
    assert list(tmp_path.iterdir()) == []


def test_unclear_empty_transcript_is_not_claimed_as_understood(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeAudioProcessor(transcript=" "))

    result = service.transcribe(b"fake audio")

    assert result.text is None
    assert result.failure_code == "transcription_unclear"


def test_audio_over_size_limit_falls_back_before_staging(tmp_path: Path) -> None:
    service = TranscriptionService(
        processor=FakeAudioProcessor(),
        stager=EncryptedAudioStager(
            encryptor=FieldEncryptor(
                "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
            ),
            parent_directory=tmp_path,
        ),
        max_bytes=4,
    )

    result = service.transcribe(b"too large")

    assert result.failure_code == "audio_too_large"
    assert list(tmp_path.iterdir()) == []
