import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin


class MatterSummary(IdMixin, TimestampMixin, Base):
    """An AI summary of a matter, kept so that it is not recomputed on every visit.

    Every generation is a new row: the latest one is shown, older ones stay as history
    of what the assistant said at the time.
    """

    __tablename__ = "matter_summaries"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("matters.id", ondelete="CASCADE"), index=True
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(8))
    # SummaryOutput (core/assistant/summary.py), personal data restored.
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The inbound items the model saw, oldest first; the content cites them as [1], [2], ...
    item_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # When the newest item the model saw arrived: anything newer makes the summary stale.
    items_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    redacted: Mapped[bool] = mapped_column(Boolean)
