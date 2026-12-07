"""Store incoming messages and files as InboundItems (normalize step of the pipeline).

Every function here writes to the session but does not commit: the caller decides
the transaction (one per message for mailbox polling, one per request for uploads).
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.channels.email.parse import ParsedEmail, parse_email
from core.inbound.extract import TextStatus, extract_text
from core.inbound.models import Channel, InboundItem, InboundStatus
from core.storage import FileStorage, safe_filename

MAX_FIELD = {"sender": 500, "subject": 1000, "message_id": 500, "external_id": 500}


@dataclass(frozen=True)
class StoredFile:
    meta: dict[str, Any]
    text: str


def clean_text(value: str) -> str:
    """PostgreSQL text and JSONB cannot hold NUL characters; mail and PDFs sometimes do."""
    return value.replace("\x00", "")


def _clip(value: str | None, field: str) -> str | None:
    return clean_text(value)[: MAX_FIELD[field]] if value else value


def store_file(
    storage: FileStorage,
    data: bytes,
    filename: str | None,
    content_type: str | None,
    *,
    original: bool = False,
) -> StoredFile:
    """Save a file and extract its text. ``original`` marks the raw message itself."""
    key = storage.save(data, filename)
    meta: dict[str, Any] = {
        "filename": safe_filename(filename),
        "content_type": clean_text(content_type)[:200] if content_type else None,
        "size": len(data),
        "storage_key": key,
    }
    if original:
        meta["original"] = True
        return StoredFile(meta, "")
    extraction = extract_text(data, content_type, filename)
    meta["text_status"] = extraction.status.value
    return StoredFile(meta, clean_text(extraction.text))


def _exists(session: Session, channel: Channel, source: str, external_id: str) -> bool:
    stmt = select(InboundItem.id).where(
        InboundItem.channel == channel,
        InboundItem.source == source,
        InboundItem.external_id == external_id,
    )
    return session.scalar(stmt) is not None


def _message_id_known(session: Session, parsed: ParsedEmail) -> bool:
    message_id = _clip(parsed.message_id, "message_id")
    stmt = select(InboundItem.id).where(InboundItem.message_id == message_id).limit(1)
    return session.scalar(stmt) is not None


def _insert(session: Session, item: InboundItem, actor: Actor) -> InboundItem | None:
    try:
        with session.begin_nested():
            session.add(item)
            session.flush()
    except IntegrityError:
        return None  # stored concurrently by another worker: same message, nothing to do
    record(
        session,
        actor,
        "inbound.receive",
        "inbound_item",
        item.id,
        {
            "channel": item.channel.value,
            "source": item.source,
            "attachments": len(item.attachments),
            "status": item.status.value,  # "failed" when only the raw message could be kept
        },
    )
    return item


def _insert_or_discard(
    session: Session,
    item: InboundItem,
    actor: Actor,
    storage: FileStorage,
    files: list[StoredFile],
) -> InboundItem | None:
    """Insert ``item``; if no row is written, remove its files so nothing is orphaned."""
    try:
        result = _insert(session, item, actor)
    except Exception:
        _discard(storage, files)
        raise
    if result is None:
        _discard(storage, files)
    return result


def _discard(storage: FileStorage, files: list[StoredFile]) -> None:
    for f in files:
        storage.delete(f.meta["storage_key"])


def quarantine_email(
    session: Session,
    raw: bytes,
    *,
    source: str,
    storage: FileStorage,
    actor: Actor,
    error: str,
) -> InboundItem | None:
    """Keep a message that could not be stored normally, so it is never lost.

    Only the raw message is saved, as a ``failed`` item with no parsed fields: the lawyer
    sees it in the failed list and can open the original. Returns None if it is already
    quarantined (same content).
    """
    external_id = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    if _exists(session, Channel.EMAIL, source, external_id):
        return None
    original = store_file(storage, raw, "original.eml", "message/rfc822", original=True)
    item = InboundItem(
        channel=Channel.EMAIL,
        source=source,
        external_id=external_id,
        received_at=datetime.now(UTC),
        attachments=[original.meta],
        references=[],
        extracted={},
        status=InboundStatus.FAILED,
        last_error=f"could not be stored: {error}"[:500],
    )
    return _insert_or_discard(session, item, actor, storage, [original])


def _attachment_text(files: list[StoredFile]) -> str | None:
    parts = [
        f"--- {f.meta['filename']} ---\n{f.text}"
        for f in files
        if f.meta.get("text_status") == TextStatus.EXTRACTED and f.text.strip()
    ]
    return "\n\n".join(parts) or None


def ingest_email(
    session: Session,
    raw: bytes,
    *,
    channel: Channel,
    source: str,
    storage: FileStorage,
    actor: Actor,
) -> InboundItem | None:
    """Store one raw e-mail. Returns None if the same message is already stored.

    A message uploaded by hand is also a duplicate when one with the same Message-ID
    already came in through any channel. The reverse is not checked on purpose: mail
    from the mailbox is always stored, so a forged Message-ID cannot suppress it.
    """
    parsed = parse_email(raw)
    message_id = _clip(parsed.message_id, "message_id")
    external_id = message_id or f"sha256:{hashlib.sha256(raw).hexdigest()}"
    external_id = external_id[: MAX_FIELD["external_id"]]
    if _exists(session, channel, source, external_id):
        return None
    if channel is Channel.UPLOAD and parsed.message_id and _message_id_known(session, parsed):
        return None

    original = store_file(storage, raw, "original.eml", "message/rfc822", original=True)
    files = [store_file(storage, a.data, a.filename, a.content_type) for a in parsed.attachments]
    stored = [original, *files]
    item = InboundItem(
        channel=channel,
        source=source,
        external_id=external_id,
        sender=_clip(parsed.sender, "sender"),
        subject=_clip(parsed.subject, "subject"),
        received_at=parsed.date or datetime.now(UTC),
        body_text=clean_text(parsed.body_text) or None,
        attachments=[original.meta, *(f.meta for f in files)],
        attachment_text=_attachment_text(files),
        message_id=_clip(parsed.message_id, "message_id"),
        in_reply_to=_clip(parsed.in_reply_to, "message_id"),
        references=[clean_text(r) for r in parsed.references if len(r) <= MAX_FIELD["message_id"]][
            -50:
        ],
        extracted={},
        status=InboundStatus.NEW,
    )
    return _insert_or_discard(session, item, actor, storage, stored)


def ingest_file(
    session: Session,
    data: bytes,
    *,
    filename: str | None,
    content_type: str | None,
    source: str,
    storage: FileStorage,
    actor: Actor,
) -> InboundItem | None:
    """Store an uploaded document (e.g. a PDF). Returns None if the same file was uploaded."""
    external_id = f"sha256:{hashlib.sha256(data).hexdigest()}"
    if _exists(session, Channel.UPLOAD, source, external_id):
        return None
    stored = store_file(storage, data, filename, content_type)
    item = InboundItem(
        channel=Channel.UPLOAD,
        source=source,
        external_id=external_id,
        subject=_clip(safe_filename(filename), "subject"),
        received_at=datetime.now(UTC),
        attachments=[stored.meta],
        attachment_text=_attachment_text([stored]),
        references=[],
        extracted={},
        status=InboundStatus.NEW,
    )
    return _insert_or_discard(session, item, actor, storage, [stored])
