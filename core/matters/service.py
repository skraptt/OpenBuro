import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.errors import NotFoundError
from core.matters.models import Client, Matter, MatterStatus
from core.matters.schemas import ClientCreate, ClientUpdate, MatterCreate, MatterUpdate
from core.schemas import changed_fields

# Audit details list *which* fields changed, never their values: the audit log is
# append-only, so personal data written into it could never be erased again.


def get_client(session: Session, client_id: uuid.UUID) -> Client:
    client = session.get(Client, client_id)
    if client is None:
        raise NotFoundError("client", client_id)
    return client


def list_clients(
    session: Session, *, q: str | None = None, limit: int = 50, offset: int = 0
) -> list[Client]:
    stmt = select(Client).order_by(Client.name, Client.id)
    if q:
        stmt = stmt.where(Client.name.icontains(q, autoescape=True))
    return list(session.scalars(stmt.limit(limit).offset(offset)))


def create_client(session: Session, data: ClientCreate, actor: Actor) -> Client:
    client = Client(**data.model_dump())
    session.add(client)
    session.flush()
    record(session, actor, "client.create", "client", client.id)
    session.commit()
    return client


def update_client(
    session: Session, client_id: uuid.UUID, data: ClientUpdate, actor: Actor
) -> Client:
    client = get_client(session, client_id)
    changes = changed_fields(data)
    for field, value in changes.items():
        setattr(client, field, value)
    record(session, actor, "client.update", "client", client.id, {"fields": sorted(changes)})
    session.commit()
    return client


def get_matter(session: Session, matter_id: uuid.UUID) -> Matter:
    matter = session.get(Matter, matter_id)
    if matter is None:
        raise NotFoundError("matter", matter_id)
    return matter


def list_matters(
    session: Session,
    *,
    client_id: uuid.UUID | None = None,
    status: MatterStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Matter]:
    stmt = select(Matter).order_by(Matter.created_at.desc(), Matter.id)
    if client_id is not None:
        stmt = stmt.where(Matter.client_id == client_id)
    if status is not None:
        stmt = stmt.where(Matter.status == status)
    return list(session.scalars(stmt.limit(limit).offset(offset)))


def create_matter(session: Session, data: MatterCreate, actor: Actor) -> Matter:
    get_client(session, data.client_id)
    matter = Matter(**data.model_dump())
    session.add(matter)
    session.flush()
    record(session, actor, "matter.create", "matter", matter.id, {"client_id": str(data.client_id)})
    session.commit()
    return matter


def update_matter(
    session: Session, matter_id: uuid.UUID, data: MatterUpdate, actor: Actor
) -> Matter:
    matter = get_matter(session, matter_id)
    changes = changed_fields(data)
    for field, value in changes.items():
        setattr(matter, field, value)
    record(session, actor, "matter.update", "matter", matter.id, {"fields": sorted(changes)})
    session.commit()
    return matter
