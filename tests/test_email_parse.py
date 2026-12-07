from datetime import UTC, datetime

from core.channels.email.parse import html_to_text, parse_email
from tests.conftest import load_eml


def test_plain_utf8_message() -> None:
    email = parse_email(load_eml("new_client.eml"))
    assert email.message_id == "<new-client-1@posta.test>"
    assert email.sender == "Zeynep Deneme <zeynep.deneme@posta.test>"
    assert email.sender_address == "zeynep.deneme@posta.test"
    assert email.subject == "Kira sözleşmesi hakkında danışmak istiyorum"
    assert email.date is not None and email.date.utcoffset() is not None
    assert "evi boşaltmamı" in email.body_text
    assert email.attachments == []


def test_windows_1254_body_and_encoded_headers() -> None:
    email = parse_email(load_eml("windows_1254.eml"))
    assert email.subject == "İhtar hakkında"
    assert email.sender == "Şirket Müdürü <mudur@sirket.test>"
    assert "Şirketimiz ödeme yapmadı" in email.body_text
    assert "İyi çalışmalar." in email.body_text


def test_iso_8859_9_body() -> None:
    email = parse_email(load_eml("iso_8859_9.eml"))
    assert email.body_text == "Ödenmemiş fatura: ğüşıöç İĞÜŞÖÇ"


def test_html_only_message_becomes_text() -> None:
    email = parse_email(load_eml("html_only.eml"))
    assert "Toplantı & görüşme" in email.body_text
    assert "Ödeme tarihi: 15.12.2026" in email.body_text
    assert "alert" not in email.body_text
    assert "color" not in email.body_text
    assert "Gizli başlık" not in email.body_text


def test_reply_headers() -> None:
    email = parse_email(load_eml("reply.eml"))
    assert email.in_reply_to == "<tebligat-2026-123@tebligat.test>"
    assert email.references == ["<older-0@tebligat.test>", "<tebligat-2026-123@tebligat.test>"]


def test_pdf_attachment() -> None:
    email = parse_email(load_eml("tebligat.eml"))
    [attachment] = email.attachments
    assert attachment.filename == "karar-2026-123.pdf"
    assert attachment.content_type == "application/pdf"
    assert attachment.data.startswith(b"%PDF-")


def test_wrong_charset_label_falls_back() -> None:
    raw = (
        b"From: a@b.test\r\nSubject: x\r\nContent-Type: text/plain; charset=unknown-8bit\r\n"
        b"Content-Transfer-Encoding: 8bit\r\n\r\n" + "Şube ödemesi".encode("cp1254")
    )
    assert parse_email(raw).body_text == "Şube ödemesi"


def test_minimal_message_without_headers() -> None:
    email = parse_email(b"just a line of text\r\n")
    assert email.message_id is None
    assert email.sender is None and email.sender_address is None
    assert email.date is None


def test_bad_date_is_ignored() -> None:
    email = parse_email(b"Date: not a date\r\nSubject: s\r\n\r\nbody")
    assert email.date is None


def test_date_without_timezone_is_utc() -> None:
    email = parse_email(b"Date: Fri, 04 Dec 2026 09:00:00\r\n\r\nbody")
    assert email.date == datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


def test_html_to_text_handles_entities_and_blocks() -> None:
    assert html_to_text("<p>a&nbsp;&amp;&nbsp;b</p><p>c</p>") == "a & b\n\nc"
