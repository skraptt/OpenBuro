"""Text extraction from attachments.

M2 reads PDFs with a text layer. Scanned PDFs (images only) are marked
``no_text`` so the lawyer knows to look at them; OCR comes in a later milestone.
Recordings (M6) are marked ``audio``; the worker transcribes them if the firm switched
transcription on (core/channels/phone/transcribe.py).
"""

import enum
import io
import logging
from collections.abc import Callable
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

log = logging.getLogger(__name__)

MAX_PDF_PAGES = 200
MAX_TEXT_CHARS = 200_000


class TextStatus(enum.StrEnum):
    EXTRACTED = "extracted"
    NO_TEXT = "no_text"  # e.g. a scanned PDF: needs OCR (not in M2)
    UNSUPPORTED = "unsupported"
    ERROR = "error"
    AUDIO = "audio"  # a recording, e.g. a voicemail: the worker may transcribe it (M6)
    TRANSCRIBED = "transcribed"


@dataclass(frozen=True)
class Extraction:
    status: TextStatus
    text: str = ""


def is_pdf(data: bytes) -> bool:
    """Judge by content, not by the declared type or name (readers allow leading bytes)."""
    return b"%PDF-" in data[:1024]


# Audio containers recognised by their first bytes (never by the declared type or name).
AUDIO_TYPES: dict[str, Callable[[bytes], bool]] = {
    "audio/wav": lambda d: d[:4] == b"RIFF" and d[8:12] == b"WAVE",
    "audio/ogg": lambda d: d[:4] == b"OggS",
    "audio/flac": lambda d: d[:4] == b"fLaC",
    "audio/mpeg": lambda d: (
        d[:3] == b"ID3" or (len(d) > 1 and d[0] == 0xFF and d[1] & 0xE0 == 0xE0)
    ),
    "audio/mp4": lambda d: d[4:8] == b"ftyp" and d[8:11] in (b"M4A", b"isom", b"mp42", b"3gp"),
    "audio/webm": lambda d: d[:4] == b"\x1aE\xdf\xa3",
}


def audio_type(data: bytes) -> str | None:
    """The audio media type of ``data``, or None if it is not a recording we know."""
    head = data[:16]
    return next((kind for kind, test in AUDIO_TYPES.items() if test(head)), None)


def extract_pdf_text(data: bytes) -> Extraction:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return Extraction(TextStatus.ERROR)
        chunks: list[str] = []
        size = 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            chunk = page.extract_text() or ""
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_TEXT_CHARS:
                break
    except (PyPdfError, ValueError, KeyError, TypeError, OSError) as exc:
        # Never log content; the exception type is enough to investigate.
        log.warning("pdf text extraction failed: %s", type(exc).__name__)
        return Extraction(TextStatus.ERROR)
    text = "\n".join(c.strip() for c in chunks if c.strip())[:MAX_TEXT_CHARS]
    return Extraction(TextStatus.EXTRACTED, text) if text else Extraction(TextStatus.NO_TEXT)


def extract_text(data: bytes, content_type: str | None, filename: str | None) -> Extraction:
    if is_pdf(data):
        return extract_pdf_text(data)
    if audio_type(data):
        return Extraction(TextStatus.AUDIO)
    if content_type in ("text/plain", "text/csv"):
        for encoding in ("utf-8", "cp1254"):
            try:
                return Extraction(TextStatus.EXTRACTED, data.decode(encoding)[:MAX_TEXT_CHARS])
            except UnicodeDecodeError:
                continue
    return Extraction(TextStatus.UNSUPPORTED)
