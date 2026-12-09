"""Voicemail transcription on the firm's own server (M6).

Recordings arrive as attachments (a phone system that e-mails voicemails) or uploads.
The worker turns them into text with faster-whisper before classification, so a
voicemail is triaged, linked and gets proposals like a written message. The audio
never leaves the server.

faster-whisper is an optional dependency (``uv sync --extra voice``, or the Docker
build argument ``OPENBURO_BUILD_EXTRAS=voice``). Models are downloaded once from
Hugging Face into OPENBURO_WHISPER_MODEL_DIR, or OPENBURO_WHISPER_MODEL can name a
local directory for servers without internet access.
"""

import io
import logging
from dataclasses import dataclass
from typing import Any, Protocol

from core.config import Settings

log = logging.getLogger(__name__)


class TranscriptionError(Exception):
    """This recording could not be transcribed (bad file, too long). Never has content."""


class TranscriberUnavailable(Exception):
    """The model cannot be used right now (not downloaded, no memory): retry later."""


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None
    duration: float  # seconds
    model: str


class Transcriber(Protocol):
    name: str  # e.g. "faster-whisper:small"

    def transcribe(self, data: bytes, *, language: str | None = None) -> Transcript: ...


class FasterWhisperTranscriber:
    def __init__(self, model: str, model_dir: str, *, max_seconds: float) -> None:
        self.model_name = model
        self.model_dir = model_dir
        self.max_seconds = max_seconds
        self.name = f"faster-whisper:{model}"
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel  # optional dependency

            try:
                # CPU with 8-bit weights: runs on an ordinary office server.
                self._model = WhisperModel(
                    self.model_name,
                    device="cpu",
                    compute_type="int8",
                    download_root=self.model_dir,
                )
            except Exception as exc:
                raise TranscriberUnavailable(type(exc).__name__) from exc
        return self._model

    def transcribe(self, data: bytes, *, language: str | None = None) -> Transcript:
        model = self._load()
        try:
            segments, info = model.transcribe(
                io.BytesIO(data), language=language or None, vad_filter=True, beam_size=5
            )
            if info.duration > self.max_seconds:
                raise TranscriptionError(
                    f"recording too long ({info.duration:.0f} s > {self.max_seconds:.0f} s)"
                )
            text = " ".join(s.text.strip() for s in segments if s.text.strip())
        except TranscriptionError:
            raise
        except Exception as exc:  # decoding or model errors
            raise TranscriptionError(type(exc).__name__) from exc
        return Transcript(text, info.language, float(info.duration), self.name)


def build_transcriber(settings: Settings) -> Transcriber | None:
    """The configured transcriber, or None when transcription is off or not installed."""
    if not settings.transcribe_enabled:
        return None
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        log.error(
            "transcription is on but faster-whisper is not installed:"
            " build with the 'voice' extra (OPENBURO_BUILD_EXTRAS=voice)"
        )
        return None
    return FasterWhisperTranscriber(
        settings.whisper_model,
        str(settings.whisper_model_dir),
        max_seconds=settings.transcribe_max_minutes * 60,
    )
