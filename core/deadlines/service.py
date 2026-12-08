import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import ActorKind
from core.audit.service import Actor, record
from core.deadlines.models import Deadline
from core.deadlines.schemas import (
    DeadlineCompute,
    DeadlineCreate,
    DeadlineFromRule,
    DeadlineUpdate,
)
from core.errors import ConflictError, ForbiddenError, NotFoundError
from core.inbound.service import get_item
from core.matters.service import get_matter
from core.packs.interface import DeadlineComputation, DeadlineContext, JurisdictionPack
from core.packs.loader import LoadedPack
from core.proposals import ProposalAction, ProposalStatus, decide, initial_state
from core.schemas import changed_fields
from core.users.models import UserRole

FINAL_STATES = (ProposalStatus.REJECTED, ProposalStatus.DONE)


def _staff_only_proposes(actor: Actor, propose: bool) -> bool:
    """Only lawyers decide on deadlines: whatever staff enter starts as a proposal."""
    return propose or (actor.kind is ActorKind.USER and actor.role != UserRole.LAWYER.value)


def _require_lawyer(actor: Actor, what: str) -> None:
    # Defence in depth: the API checks the role too (LawyerDep).
    if actor.kind is not ActorKind.USER or actor.role != UserRole.LAWYER.value:
        raise ForbiddenError(f"only a lawyer can {what} a deadline")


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
    initial_state(deadline, actor, propose=_staff_only_proposes(actor, data.propose))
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
    _require_lawyer(actor, "change")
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
    _require_lawyer(actor, action.value)
    deadline = get_deadline(session, deadline_id)
    decide(session, deadline, "deadline", deadline.id, action, actor)
    return deadline


# --- Computed deadlines (M3) -----------------------------------------------------------


def _pack(packs: dict[str, LoadedPack], pack_id: str) -> JurisdictionPack:
    loaded = packs.get(pack_id)
    if loaded is None:
        raise NotFoundError("pack", pack_id)
    return loaded.pack


def compute(
    session: Session, packs: dict[str, LoadedPack], data: DeadlineCompute
) -> DeadlineComputation:
    """Preview a deadline from a pack rule. Nothing is stored."""
    matter = get_matter(session, data.matter_id) if data.matter_id else None
    context = DeadlineContext(
        court_recess_exempt=data.court_recess_exempt
        if data.court_recess_exempt is not None
        else bool(matter and matter.court_recess_exempt),
        region=data.region if data.region is not None else (matter.region if matter else None),
    )
    return compute_with(
        _pack(packs, data.pack_id), data.pack_id, data.rule_id, data.trigger_date, context
    )


def compute_with(
    pack: JurisdictionPack,
    pack_id: str,
    rule_id: str,
    trigger: date,
    context: DeadlineContext,
) -> DeadlineComputation:
    """Run a pack's computation and record whether a lawyer verified the rule."""
    try:
        computation = pack.compute_deadline(rule_id, trigger, context)
    except KeyError as exc:
        raise NotFoundError("deadline rule", f"{pack_id}/{rule_id}") from exc
    rule = next((r for r in pack.deadline_rules() if r.id == rule_id), None)
    computation.rule_verified = bool(rule and rule.verified_by)
    return computation


def add_computed(
    session: Session,
    computation: DeadlineComputation,
    actor: Actor,
    *,
    matter_id: uuid.UUID | None,
    inbound_item_id: uuid.UUID | None,
    propose: bool,
    title: str | None = None,
    description: str | None = None,
    service_estimate: str | None = None,
) -> Deadline:
    """Store a computed deadline (no commit). ``service_estimate`` marks a guessed trigger."""
    stored = computation.model_dump(mode="json")
    if service_estimate:
        stored["warnings"] = [service_estimate, *stored["warnings"]]
        stored["trigger_estimated"] = True
    deadline = Deadline(
        title=title or f"{computation.rule_title} ({computation.legal_basis})",
        description=description,
        due_date=computation.due_date,
        trigger_date=computation.trigger_date,
        pack_id=computation.pack_id,
        rule_id=computation.rule_id,
        computation=stored,
        matter_id=matter_id,
        inbound_item_id=inbound_item_id,
    )
    initial_state(deadline, actor, propose=_staff_only_proposes(actor, propose))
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
            "trigger_date": computation.trigger_date.isoformat(),
            "trigger_estimated": bool(service_estimate),
            "pack_id": computation.pack_id,
            "rule_id": computation.rule_id,
            "warnings": len(stored["warnings"]),
        },
    )
    return deadline


def create_from_rule(
    session: Session, packs: dict[str, LoadedPack], data: DeadlineFromRule, actor: Actor
) -> Deadline:
    computation = compute(session, packs, data)
    if data.inbound_item_id is not None:
        get_item(session, data.inbound_item_id)
    deadline = add_computed(
        session,
        computation,
        actor,
        matter_id=data.matter_id,
        inbound_item_id=data.inbound_item_id,
        propose=data.propose,
        title=data.title,
        description=data.description,
    )
    session.commit()
    return deadline
