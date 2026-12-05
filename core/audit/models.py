import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, str_enum


class ActorKind(enum.StrEnum):
    USER = "user"
    AI = "ai"
    SYSTEM = "system"


class AuditEvent(IdMixin, Base):
    """Append-only record of every change and every AI action.

    The database rejects UPDATE, DELETE and TRUNCATE on this table (see the
    initial migration), so a row, once written, cannot be altered from the app.
    """

    __tablename__ = "audit_events"

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    actor_kind: Mapped[ActorKind] = mapped_column(str_enum(ActorKind, "actor_kind"))
    # RESTRICT: a user who appears in the audit log cannot be hard-deleted (deactivate instead).
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # Which LLM produced this action, when an AI was involved.
    model: Mapped[str | None] = mapped_column(String(200))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
