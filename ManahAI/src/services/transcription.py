from __future__ import annotations

import base64
import io
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Protocol

from src.core.security import FieldEncryptor


class AudioProcessingUnavailable(Exception):
    """Raised when audio decoding or speech recognition cannot complete."""


@dataclass(frozen=True)
class DecodedAudio:
    samples: object = field(repr=False)
    duration_seconds: float


@dataclass(frozen=True)
class TranscriptionResult:
    text: str | None
    status: str
    failure_code: str | None = None
    quick_replies: tuple[str, ...] = ()


class AudioProcessor(Protocol):
    def decode(self, audio: bytes) -> DecodedAudio:
        """Decode audio to an in-memory representation."""

    def transcribe(self, audio: DecodedAudio, *, language: str | None) -> str:
        """Transcribe decoded audio without persisting its contents."""


class EncryptedAudioStager:
    def __init__(self, *, encryptor: FieldEncryptor, parent_directory: Path | None = None):
        self._encryptor = encryptor
        self._parent_directory = parent_directory

    @contextmanager
    def stage(self, audio: bytes) -> Iterator[bytearray]:
        if not audio:
            raise ValueError("Audio input must not be empty.")
        directory = tempfile.TemporaryDirectory(
            prefix="manahai-audio-",
            dir=self._parent_directory,
        )
        try:
            path = Path(directory.name) / "audio.enc"
            ciphertext = self._encryptor.encrypt(
                base64.b64encode(audio).decode("ascii")
            ).encode("ascii")
            path.write_bytes(ciphertext)
            decrypted = self._encryptor.decrypt(path.read_bytes().decode("ascii"))
            staged = bytearray(base64.b64decode(decrypted, validate=True))
            yield staged
        finally:
            if "staged" in locals():
                staged[:] = b"\x00" * len(staged)
            directory.cleanup()


class TranscriptionService:
    QUICK_REPLIES = ("1 Panic", "2 Agitation", "3 Emergency")

    def __init__(
        self,
        *,
        processor: AudioProcessor,
        stager: EncryptedAudioStager,
        max_duration_seconds: int = 60,
        max_bytes: int = 16 * 1024 * 1024,
    ) -> None:
        if max_duration_seconds < 1 or max_bytes < 1:
            raise ValueError("Audio limits must be positive.")
        self._processor = processor
        self._stager = stager
        self._max_duration = max_duration_seconds
        self._max_bytes = max_bytes

    def transcribe(
        self,
        audio: bytes,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        if not audio:
            return self._fallback("empty_audio")
        if len(audio) > self._max_bytes:
            return self._fallback("audio_too_large")

        try:
            with self._stager.stage(audio) as staged:
                decoded = self._processor.decode(bytes(staged))
                if (
                    decoded.duration_seconds <= 0
                    or decoded.duration_seconds > self._max_duration
                ):
                    return self._fallback("audio_duration_out_of_range")
                text = self._processor.transcribe(decoded, language=language).strip()
        except AudioProcessingUnavailable:
            return self._fallback("transcription_unavailable")

        if not text:
            return self._fallback("transcription_unclear")
        return TranscriptionResult(text=text, status="transcribed")

    def _fallback(self, failure_code: str) -> TranscriptionResult:
        return TranscriptionResult(
            text=None,
            status="fallback",
            failure_code=failure_code,
            quick_replies=self.QUICK_REPLIES,
        )


class FasterWhisperProcessor:
    """In-memory Faster-Whisper adapter. Model loading is managed by the caller."""

    def __init__(self, model) -> None:
        self._model = model

    def decode(self, audio: bytes) -> DecodedAudio:
        from faster_whisper.audio import decode_audio

        try:
            samples = decode_audio(io.BytesIO(audio), sampling_rate=16000)
        except (OSError, RuntimeError, ValueError) as error:
            raise AudioProcessingUnavailable("Audio decoding failed.") from error
        duration = len(samples) / 16000
        return DecodedAudio(samples=samples, duration_seconds=duration)

    def transcribe(self, audio: DecodedAudio, *, language: str | None) -> str:
        try:
            segments, _info = self._model.transcribe(
                audio.samples,
                language=language,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            return " ".join(segment.text.strip() for segment in segments).strip()
        except (OSError, RuntimeError, ValueError) as error:
            raise AudioProcessingUnavailable("Speech recognition failed.") from error
