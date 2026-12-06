from pathlib import Path

import pytest

from core.inbound.extract import TextStatus, extract_pdf_text, extract_text
from core.storage import FileStorage, StorageError, safe_filename
from tests.pdfgen import build_pdf


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("karar.pdf", "karar.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\boot.ini", "boot.ini"),
        ("..", "file"),
        ("", "file"),
        (None, "file"),
        ("dilekçe örneği.pdf", "dilekçe örneği.pdf"),
        ("a<b>|c?.pdf", "a_b_c_.pdf"),
    ],
)
def test_safe_filename(name: str | None, expected: str) -> None:
    assert safe_filename(name) == expected


def test_long_filename_keeps_extension() -> None:
    name = safe_filename("x" * 300 + ".pdf")
    assert len(name) <= 120 and name.endswith(".pdf")


def test_save_and_read(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path)
    key = storage.save(b"data", "../evil.pdf")
    assert ".." not in key and key.endswith("/evil.pdf")
    assert storage.read(key) == b"data"
    assert (tmp_path / key).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("key", ["../outside", "/etc/passwd", "a/../../b", "a\\b", "", "x\x00"])
def test_keys_cannot_escape(tmp_path: Path, key: str) -> None:
    with pytest.raises(StorageError):
        FileStorage(tmp_path / "root").read(key)


def test_pdf_with_text_layer() -> None:
    result = extract_pdf_text(build_pdf(["Esas No: 2026/123"]))
    assert result.status is TextStatus.EXTRACTED
    assert "2026/123" in result.text


def test_scanned_pdf_has_no_text() -> None:
    assert extract_pdf_text(build_pdf(None)).status is TextStatus.NO_TEXT


def test_broken_pdf_is_an_error_not_a_crash() -> None:
    assert extract_pdf_text(b"%PDF-1.4 broken").status is TextStatus.ERROR


def test_other_types() -> None:
    assert extract_text("ğüş".encode(), "text/plain", "a.txt").text == "ğüş"
    assert extract_text(b"\x89PNG", "image/png", "a.png").status is TextStatus.UNSUPPORTED
    assert extract_text(build_pdf(["x"]), "application/octet-stream", "a.bin").status is (
        TextStatus.EXTRACTED
    )
