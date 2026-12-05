import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.deadlines.models import Deadline
from core.deadlines.schemas import DeadlineCreate, DeadlineUpdate
from core.errors import ConflictError, NotFoundError
from core.inbound.service import get_item
from core.matters.service import get_matter
from core.proposals import ProposalAction, ProposalStatus, decide, initial_state
from core.schemas import changed_fields

FINAL_STATES = (ProposalStatus.REJECTED, ProposalStatus.DONE)


def get_deadline(session: Session, deadline_id: uuid.UUID) -> Deadline:
    deadline = session.get(Deadline, deadline_id)
    if deadline is None:
        raise NotFoundError("deadline", deadline_id)
    return deadline


def list_deadlines(
    session: Session,
    *,
    status: ProposalStatus | None = None,
    matter_id: uuid.UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Deadline]:
    stmt = select(Deadline).order_by(Deadline.due_date, Deadline.created_at, Deadline.id)
    if status is not None:
        stmt = stmt.where(Deadline.status == status)
    if matter_id is not None:
        stmt = stmt.where(Deadline.matter_id == matter_id)
    if due_from is not None:
        stmt = stmt.where(Deadline.due_date >= due_from)
    if due_to is not None:
        stmt = stmt.where(Deadline.due_date <= due_to)
    return list(session.scalars(stmt.limit(limit).offset(offset)))


def create_deadline(session: Session, data: DeadlineCreate, actor: Actor) -> Deadline:
    if data.matter_id is not None:
        get_matter(session, data.matter_id)
    if data.inbound_item_id is not None:
        get_item(session, data.inbound_item_id)
    deadline = Deadline(**data.model_dump(exclude={"propose"}))
    initial_state(deadline, actor, propose=data.propose)
    session.add(deadline)
    session.flush()
    record(
        session,
        actor,
        "deadline.create",
        "deadline",
        deadline.id,
        {
            "status": deadline.status.value,
            "due_date": deadline.due_date.isoformat(),
            "pack_id": deadline.pack_id,
            "rule_id": deadline.rule_id,
        },
    )
    session.commit()
    return deadline


def update_deadline(
    session: Session, deadline_id: uuid.UUID, data: DeadlineUpdate, actor: Actor
) -> Deadline:
    deadline = get_deadline(session, deadline_id)
    if deadline.status in FINAL_STATES:
        raise ConflictError(f"a {deadline.status.value} deadline can no longer be edited")
    changes = changed_fields(data)
    if changes.get("matter_id") is not None:
        get_matter(session, changes["matter_id"])
    detail: dict[str, object] = {"fields": sorted(changes)}
    if "due_date" in changes and changes["due_date"] != deadline.due_date:
        # A moved deadline is legally significant: keep both dates in the audit trail.
        detail["due_date"] = {
            "from": deadline.due_date.isoformat(),
            "to": changes["due_date"].isoformat(),
        }
    for field, value in changes.items():
        setattr(deadline, field, value)
    record(session, actor, "deadline.update", "deadline", deadline.id, detail)
    session.commit()
    return deadline


def act_on_deadline(
    session: Session, deadline_id: uuid.UUID, action: ProposalAction, actor: Actor
) -> Deadline:
    deadline = get_deadline(session, deadline_id)
    decide(session, deadline, "deadline", deadline.id, action, actor)
    return deadline
