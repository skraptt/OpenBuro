"""Text extraction from attachments.

M2 reads PDFs with a text layer. Scanned PDFs (images only) are marked
``no_text`` so the lawyer knows to look at them; OCR comes in a later milestone.
"""

import enum
import io
import logging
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


@dataclass(frozen=True)
class Extraction:
    status: TextStatus
    text: str = ""


def is_pdf(content_type: str | None, filename: str | None, data: bytes) -> bool:
    return (
        content_type == "application/pdf"
        or (filename or "").lower().endswith(".pdf")
        or data.startswith(b"%PDF-")
    )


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
    if is_pdf(content_type, filename, data):
        return extract_pdf_text(data)
    if content_type in ("text/plain", "text/csv"):
        for encoding in ("utf-8", "cp1254"):
            try:
                return Extraction(TextStatus.EXTRACTED, data.decode(encoding)[:MAX_TEXT_CHARS])
            except UnicodeDecodeError:
                continue
    return Extraction(TextStatus.UNSUPPORTED)
