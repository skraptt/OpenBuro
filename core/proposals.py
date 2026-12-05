"""Shared "AI proposes, the lawyer decides" lifecycle for tasks and deadlines.

proposed ──approve──▶ approved ──complete──▶ done
    └─────reject────▶ rejected
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, Session, mapped_column

from core.audit.models import ActorKind
from core.audit.service import Actor
from core.audit.service import record as audit_record
from core.db import str_enum
from core.errors import ConflictError, ForbiddenError


class ProposalStatus(enum.StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    DONE = "done"


class ProposalAction(enum.StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    COMPLETE = "complete"


_TRANSITIONS: dict[ProposalAction, tuple[ProposalStatus, ProposalStatus]] = {
    ProposalAction.APPROVE: (ProposalStatus.PROPOSED, ProposalStatus.APPROVED),
    ProposalAction.REJECT: (ProposalStatus.PROPOSED, ProposalStatus.REJECTED),
    ProposalAction.COMPLETE: (ProposalStatus.APPROVED, ProposalStatus.DONE),
}


class ProposalMixin:
    """Columns shared by every record that a human must approve before it counts."""

    matter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matters.id", ondelete="RESTRICT"), index=True
    )
    inbound_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inbound_items.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[ProposalStatus] = mapped_column(
        str_enum(ProposalStatus, "proposal_status"), index=True
    )
    # Who created the record: a user directly, or the AI/system as a proposal.
    origin: Mapped[ActorKind] = mapped_column(str_enum(ActorKind, "proposal_origin"))
    # The human who approved or rejected it.
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def apply_transition(
    record: ProposalMixin, action: ProposalAction, actor_id: uuid.UUID
) -> tuple[ProposalStatus, ProposalStatus]:
    """Move ``record`` through the lifecycle, or raise ConflictError. Returns (old, new)."""
    expected, target = _TRANSITIONS[action]
    if record.status is not expected:
        raise ConflictError(
            f"cannot {action.value} a record in status '{record.status.value}'"
            f" (expected '{expected.value}')"
        )
    old = record.status
    record.status = target
    if action in (ProposalAction.APPROVE, ProposalAction.REJECT):
        record.decided_by_id = actor_id
        record.decided_at = datetime.now(UTC)
    return old, target


def initial_state(record: ProposalMixin, actor: Actor, *, propose: bool) -> None:
    """Set status/origin for a new record.

    A user creating a record directly has already decided, so it starts approved.
    Anything created by the AI or the system, or explicitly as a proposal, starts
    as 'proposed' and waits for a human.
    """
    record.origin = actor.kind
    if actor.kind is ActorKind.USER and not propose:
        record.status = ProposalStatus.APPROVED
        record.decided_by_id = actor.user_id
        record.decided_at = datetime.now(UTC)
    else:
        record.status = ProposalStatus.PROPOSED


def decide(
    session: Session,
    record: ProposalMixin,
    entity_type: str,
    entity_id: uuid.UUID,
    action: ProposalAction,
    actor: Actor,
) -> None:
    """Approve, reject or complete a record. Only a human user may do this."""
    if actor.kind is not ActorKind.USER or actor.user_id is None:
        raise ForbiddenError(f"only a user can {action.value} a {entity_type}")
    old, new = apply_transition(record, action, actor.user_id)
    audit_record(
        session,
        actor,
        f"{entity_type}.{action.value}",
        entity_type,
        entity_id,
        {"from": old.value, "to": new.value},
    )
    session.commit()
