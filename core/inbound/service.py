import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.channels.email.parse import parse_email
from core.errors import ConflictError, NotFoundError, UnsupportedMediaError
from core.inbound.extract import audio_type, is_pdf
from core.inbound.ingest import ingest_email, ingest_file
from core.inbound.models import (
    AUTO_LINK_METHODS,
    Channel,
    Classification,
    InboundItem,
    InboundStatus,
    LinkMethod,
)
from core.inbound.schemas import InboundItemCreate, InboundItemUpdate
from core.matters.service import get_matter
from core.schemas import changed_fields
from core.storage import FileStorage

UPLOAD_SOURCE = "upload"


def get_item(session: Session, item_id: uuid.UUID) -> InboundItem:
    item = session.get(InboundItem, item_id)
    if item is None:
        raise NotFoundError("inbound_item", item_id)
    return item


def list_items(
    session: Session,
    *,
    status: InboundStatus | None = None,
    matter_id: uuid.UUID | None = None,
    classification: Classification | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[InboundItem]:
    stmt = select(InboundItem).order_by(InboundItem.received_at.desc(), InboundItem.id)
    if status is not None:
        stmt = stmt.where(InboundItem.status == status)
    if matter_id is not None:
        stmt = stmt.where(InboundItem.matter_id == matter_id)
    if classification is not None:
        stmt = stmt.where(InboundItem.classification == classification)
    return list(session.scalars(stmt.limit(limit).offset(offset)))


def create_item(session: Session, data: InboundItemCreate, actor: Actor) -> InboundItem:
    if data.matter_id is not None:
        get_matter(session, data.matter_id)
    item = InboundItem(**data.model_dump(exclude={"attachments"}))
    item.attachments = [a.model_dump(mode="json") for a in data.attachments]
    item.references = []
    item.extracted = {}
    item.status = InboundStatus.LINKED if data.matter_id else InboundStatus.NEW
    if data.matter_id:
        item.link_method = LinkMethod.USER
    session.add(item)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("this item was already received (same channel, source and id)") from exc
    record(
        session,
        actor,
        "inbound.create",
        "inbound_item",
        item.id,
        {"channel": item.channel.value, "source": item.source},
    )
    session.commit()
    return item


def update_item(
    session: Session, item_id: uuid.UUID, data: InboundItemUpdate, actor: Actor
) -> InboundItem:
    item = get_item(session, item_id)
    changes = changed_fields(data)
    if changes.get("matter_id") is not None:
        get_matter(session, changes["matter_id"])
        # Linking to a matter advances a fresh item unless a status was given explicitly.
        if "status" not in changes and item.status in (InboundStatus.NEW, InboundStatus.CLASSIFIED):
            changes["status"] = InboundStatus.LINKED
    if "matter_id" in changes:
        # A person decided: this replaces any automatic link or pending suggestion.
        item.link_method = LinkMethod.USER if changes["matter_id"] else None
        item.suggested_matter_id = None
    for field, value in changes.items():
        setattr(item, field, value)
    detail: dict[str, object] = {"fields": sorted(changes)}
    if "matter_id" in changes:
        detail["matter_id"] = str(changes["matter_id"]) if changes["matter_id"] else None
    record(session, actor, "inbound.update", "inbound_item", item.id, detail)
    session.commit()
    return item


def reprocess_item(session: Session, item_id: uuid.UUID, actor: Actor) -> InboundItem:
    """Queue an item for the pipeline again (e.g. after a failure or a settings change).

    Decisions a person already made are kept: a manual link stays, rejected matter
    suggestions are not suggested again, existing task proposals are not duplicated.
    """
    item = get_item(session, item_id)
    if item.status is InboundStatus.ARCHIVED:
        raise ConflictError("an archived item cannot be reprocessed")
    item.processed_at = None
    item.attempts = 0
    item.next_attempt_at = None
    item.last_error = None
    if item.status is InboundStatus.FAILED:
        item.status = InboundStatus.NEW
    record(session, actor, "inbound.reprocess", "inbound_item", item.id)
    session.commit()
    return item


def confirm_link(session: Session, item_id: uuid.UUID, actor: Actor) -> InboundItem:
    """Accept the suggested matter."""
    item = get_item(session, item_id)
    if item.suggested_matter_id is None:
        raise ConflictError("this item has no suggested matter to confirm")
    matter_id = item.suggested_matter_id
    get_matter(session, matter_id)
    item.matter_id = matter_id
    item.suggested_matter_id = None
    item.link_method = LinkMethod.SUGGESTION
    if item.status in (InboundStatus.NEW, InboundStatus.CLASSIFIED):
        item.status = InboundStatus.LINKED
    record(
        session,
        actor,
        "inbound.link.confirm",
        "inbound_item",
        item.id,
        {"matter_id": str(matter_id)},
    )
    session.commit()
    return item


def reject_link(session: Session, item_id: uuid.UUID, actor: Actor) -> InboundItem:
    """Reject the suggested matter, or undo an automatic link."""
    item = get_item(session, item_id)
    if item.suggested_matter_id is not None:
        rejected = item.suggested_matter_id
        item.suggested_matter_id = None
        item.link_method = None if item.matter_id is None else item.link_method
    elif item.matter_id is not None and item.link_method in AUTO_LINK_METHODS:
        rejected = item.matter_id
        item.matter_id = None
        item.link_method = None
        if item.status is InboundStatus.LINKED:
            item.status = InboundStatus.CLASSIFIED if item.classification else InboundStatus.NEW
    else:
        raise ConflictError("nothing to reject: no suggestion and no automatic link")
    # Remember the decision so that reprocessing does not suggest this matter again.
    previous = item.extracted.get("rejected_matter_ids", [])
    item.extracted = item.extracted | {"rejected_matter_ids": [*previous, str(rejected)]}
    record(
        session, actor, "inbound.link.reject", "inbound_item", item.id, {"matter_id": str(rejected)}
    )
    session.commit()
    return item


def upload(
    session: Session,
    data: bytes,
    *,
    filename: str | None,
    content_type: str | None,
    storage: FileStorage,
    actor: Actor,
) -> InboundItem:
    """Take in an uploaded .eml, PDF or recording (a voicemail). The worker processes it
    like any other item; recordings are transcribed if transcription is on."""
    if not data:
        raise UnsupportedMediaError("the uploaded file is empty")
    if (filename or "").lower().endswith(".eml") or content_type == "message/rfc822":
        parsed = parse_email(data)
        if not (parsed.sender or parsed.subject or parsed.message_id or parsed.date):
            raise UnsupportedMediaError("the uploaded .eml file is not an e-mail message")
        item = ingest_email(
            session,
            data,
            channel=Channel.UPLOAD,
            source=UPLOAD_SOURCE,
            storage=storage,
            actor=actor,
        )
    elif is_pdf(data) or audio_type(data):
        item = ingest_file(
            session,
            data,
            filename=filename,
            # The type comes from the content, never from what the browser claims.
            content_type="application/pdf" if is_pdf(data) else audio_type(data),
            source=UPLOAD_SOURCE,
            storage=storage,
            actor=actor,
        )
    else:
        raise UnsupportedMediaError(
            "only .eml messages, PDF documents and audio recordings can be uploaded"
        )
    if item is None:
        session.rollback()
        raise ConflictError("this message or file was already received")
    session.commit()
    return item
