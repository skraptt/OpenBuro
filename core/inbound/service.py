import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.errors import ConflictError, NotFoundError
from core.inbound.models import Classification, InboundItem, InboundStatus
from core.inbound.schemas import InboundItemCreate, InboundItemUpdate
from core.matters.service import get_matter
from core.schemas import changed_fields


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
    item.status = InboundStatus.LINKED if data.matter_id else InboundStatus.NEW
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
    for field, value in changes.items():
        setattr(item, field, value)
    detail: dict[str, object] = {"fields": sorted(changes)}
    if "matter_id" in changes:
        detail["matter_id"] = str(changes["matter_id"]) if changes["matter_id"] else None
    record(session, actor, "inbound.update", "inbound_item", item.id, detail)
    session.commit()
    return item
