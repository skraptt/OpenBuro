"""Write and read the audit log. Writes join the caller's transaction (no separate commit)."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import ActorKind, AuditEvent


@dataclass(frozen=True)
class Actor:
    """Who performs an action: a user, the AI (with the model name) or the system."""

    kind: ActorKind
    user_id: uuid.UUID | None = None
    model: str | None = None
    # The user's role ("lawyer", "staff"), for permission checks in services.
    role: str | None = None

    @classmethod
    def user(cls, user_id: uuid.UUID, role: str | None = None) -> "Actor":
        return cls(kind=ActorKind.USER, user_id=user_id, role=role)

    @classmethod
    def system(cls) -> "Actor":
        return cls(kind=ActorKind.SYSTEM)

    @classmethod
    def ai(cls, model: str) -> "Actor":
        return cls(kind=ActorKind.AI, model=model)


def record(
    session: Session,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    detail: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add an audit event to the session; it is committed together with the change it describes."""
    event = AuditEvent(
        actor_kind=actor.kind,
        actor_user_id=actor.user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        model=actor.model,
        detail=detail or {},
    )
    session.add(event)
    return event


def list_events(
    session: Session,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AuditEvent]:
    stmt = select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id)
    if entity_type is not None:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    return list(session.scalars(stmt.limit(limit).offset(offset)))
