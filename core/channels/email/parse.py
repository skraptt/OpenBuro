"""Turn a raw RFC 5322 message (.eml bytes) into plain fields.

Handles the encodings Turkish mail actually arrives in (UTF-8, ISO-8859-9,
windows-1254, RFC 2047 encoded headers), HTML-only messages and attachments.
Nothing here touches the database or the network.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

MSG_ID = re.compile(r"<[^<>\s]+>")

# Charsets that mail clients mislabel or that Python does not know under that name.
_CHARSET_ALIASES = {
    "x-mac-turkish": "mac_turkish",
    "windows-1254": "cp1254",
    "iso-8859-9": "iso8859_9",
    "latin5": "iso8859_9",
}


@dataclass
class ParsedAttachment:
    filename: str | None
    content_type: str
    data: bytes


@dataclass
class ParsedEmail:
    message_id: str | None
    in_reply_to: str | None
    references: list[str]
    sender: str | None
    sender_address: str | None
    subject: str | None
    date: datetime | None
    body_text: str
    attachments: list[ParsedAttachment] = field(default_factory=list)


class _TextExtractor(HTMLParser):
    _BLOCK = frozenset(
        {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote"}
    )
    _SKIP = frozenset({"script", "style", "head", "title"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    return normalize_whitespace("".join(extractor.parts))


def normalize_whitespace(text: str) -> str:
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _decode_text_part(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = (part.get_content_charset() or "utf-8").lower()
    charset = _CHARSET_ALIASES.get(charset, charset)
    try:
        return payload.decode(charset)
    except (LookupError, UnicodeDecodeError):
        pass
    # Unknown or wrong label: UTF-8 if it decodes cleanly, else the Turkish codepage.
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("cp1254", errors="replace")


def _header(msg: EmailMessage, name: str) -> str | None:
    try:
        value = msg.get(name)
    except (ValueError, IndexError):  # malformed header the policy cannot parse
        raw = msg.get_all(name, failobj=[None])
        value = raw[0] if raw else None
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def _first_msg_id(value: str | None) -> str | None:
    if not value:
        return None
    match = MSG_ID.search(value)
    return match.group(0) if match else value.strip() or None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _attachment_bytes(part: EmailMessage) -> bytes:
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload(0) if part.is_multipart() else part.get_payload()
        if isinstance(inner, Message):
            return inner.as_bytes()
    payload = part.get_payload(decode=True)
    if isinstance(payload, bytes):
        return payload
    return str(part.get_payload()).encode()


def _body(msg: EmailMessage) -> str:
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is None:
        return ""
    text = _decode_text_part(body)
    if body.get_content_type() == "text/html":
        return html_to_text(text)
    return normalize_whitespace(text)


def _attachments(msg: EmailMessage) -> list[ParsedAttachment]:
    if not msg.is_multipart():
        return []
    result: list[ParsedAttachment] = []
    for part in msg.iter_attachments():
        if not isinstance(part, EmailMessage):
            continue
        if part.is_multipart():
            # e.g. a multipart/alternative that is not the chosen body: skip the wrapper.
            continue
        filename = part.get_filename()
        if filename is None and part.get_content_maintype() == "text":
            continue  # alternative body representation, not a file
        result.append(
            ParsedAttachment(
                filename=filename,
                content_type=part.get_content_type(),
                data=_attachment_bytes(part),
            )
        )
    return result


def parse_email(raw: bytes) -> ParsedEmail:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    assert isinstance(msg, EmailMessage)
    sender = _header(msg, "From")
    addresses = getaddresses([sender]) if sender else []
    address = addresses[0][1].lower() if addresses and "@" in addresses[0][1] else None
    references = MSG_ID.findall(_header(msg, "References") or "")
    return ParsedEmail(
        message_id=_first_msg_id(_header(msg, "Message-ID")),
        in_reply_to=_first_msg_id(_header(msg, "In-Reply-To")),
        references=references,
        sender=sender,
        sender_address=address,
        subject=_header(msg, "Subject"),
        date=_parse_date(_header(msg, "Date")),
        body_text=_body(msg),
        attachments=_attachments(msg),
    )
