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
    DeadlineRecompute,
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


def trigger_is_estimate(deadline: Deadline) -> bool:
    """The trigger date was guessed (e.g. from when an e-mail arrived) and not yet confirmed."""
    return bool(deadline.computation.get("trigger_estimated"))


def act_on_deadline(
    session: Session, deadline_id: uuid.UUID, action: ProposalAction, actor: Actor
) -> Deadline:
    _require_lawyer(actor, action.value)
    deadline = get_deadline(session, deadline_id)
    if action is ProposalAction.APPROVE and trigger_is_estimate(deadline):
        # A guessed service date must not become an approved deadline unnoticed.
        raise ConflictError(
            "the trigger date is an estimate: recompute the deadline with the real date"
            " (or the same date, to confirm it) before approving"
        )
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
    return compute_with(
        _pack(packs, data.pack_id),
        data.pack_id,
        data.rule_id,
        data.trigger_date,
        _context_for(session, data),
    )


def _context_for(session: Session, data: DeadlineCompute) -> DeadlineContext:
    matter = get_matter(session, data.matter_id) if data.matter_id else None
    return DeadlineContext(
        court_recess_exempt=data.court_recess_exempt
        if data.court_recess_exempt is not None
        else bool(matter and matter.court_recess_exempt),
        region=data.region if data.region is not None else (matter.region if matter else None),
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


def computed_context(session: Session, deadline: Deadline) -> DeadlineContext:
    """The facts a stored deadline was computed with (as saved, else the matter's)."""
    saved = deadline.computation.get("context") or {}
    matter = get_matter(session, deadline.matter_id) if deadline.matter_id else None
    return DeadlineContext(
        court_recess_exempt=saved.get(
            "court_recess_exempt", bool(matter and matter.court_recess_exempt)
        ),
        region=saved.get("region", matter.region if matter else None),
    )


def recompute_deadline(
    session: Session,
    packs: dict[str, LoadedPack],
    deadline_id: uuid.UUID,
    data: DeadlineRecompute,
    actor: Actor,
) -> Deadline:
    """Compute a stored deadline again, e.g. from the real service date. Lawyers only.

    This also confirms a guessed trigger date. The status does not change: a proposal
    stays a proposal and still has to be approved, with the new date in view.
    """
    _require_lawyer(actor, "recompute")
    deadline = get_deadline(session, deadline_id)
    if deadline.status in FINAL_STATES:
        raise ConflictError(f"a {deadline.status.value} deadline can no longer be recomputed")
    if not deadline.pack_id or not deadline.rule_id:
        raise ConflictError("this deadline was entered by hand: change its due date instead")
    context = computed_context(session, deadline)
    if data.court_recess_exempt is not None:
        context.court_recess_exempt = data.court_recess_exempt
    if data.region is not None:
        context.region = data.region or None
    computation = compute_with(
        _pack(packs, deadline.pack_id),
        deadline.pack_id,
        deadline.rule_id,
        data.trigger_date,
        context,
    )
    before = {
        "trigger_date": deadline.trigger_date.isoformat() if deadline.trigger_date else None,
        "due_date": deadline.due_date.isoformat(),
        "trigger_estimated": trigger_is_estimate(deadline),
    }
    stored = computation.model_dump(mode="json")
    stored["context"] = context.model_dump(mode="json")
    stored["recomputed_from"] = before
    deadline.computation = stored
    deadline.trigger_date = computation.trigger_date
    deadline.due_date = computation.due_date
    record(
        session,
        actor,
        "deadline.recompute",
        "deadline",
        deadline.id,
        {
            "trigger_date": {"from": before["trigger_date"], "to": stored["trigger_date"]},
            "due_date": {"from": before["due_date"], "to": stored["due_date"]},
            "confirmed_estimate": before["trigger_estimated"],
            "court_recess_exempt": context.court_recess_exempt,
            "warnings": len(computation.warnings),
        },
    )
    session.commit()
    return deadline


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
    context: DeadlineContext | None = None,
) -> Deadline:
    """Store a computed deadline (no commit). ``service_estimate`` marks a guessed trigger.

    ``context`` is kept so that a later recompute counts the same way.
    """
    stored = computation.model_dump(mode="json")
    if context is not None:
        stored["context"] = context.model_dump(mode="json")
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
    context = _context_for(session, data)
    computation = compute_with(
        _pack(packs, data.pack_id), data.pack_id, data.rule_id, data.trigger_date, context
    )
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
        context=context,
    )
    session.commit()
    return deadline
