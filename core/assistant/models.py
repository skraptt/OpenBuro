import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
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


class ReplyDraft(IdMixin, TimestampMixin, Base):
    """A reply to an inbound item, drafted by the AI and edited by a person.

    OpenBüro never sends it: the lawyer copies it or downloads it as an .eml file and
    sends it from their own mail program.
    """

    __tablename__ = "reply_drafts"

    inbound_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inbound_items.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(200))
    # "auto" (the language of the incoming message) or a language code.
    language: Mapped[str] = mapped_column(String(8))
    # What the lawyer asked the reply to say (optional).
    instruction: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(1000))
    body: Mapped[str] = mapped_column(Text)
    # Things the lawyer must check or fill in before sending.
    notes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    redacted: Mapped[bool] = mapped_column(Boolean)
    # Changed by a person after the AI wrote it.
    edited: Mapped[bool] = mapped_column(Boolean, default=False)


class MatterQuestion(IdMixin, TimestampMixin, Base):
    """A lawyer's question about a matter and the assistant's answer."""

    __tablename__ = "matter_questions"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("matters.id", ondelete="CASCADE"), index=True
    )
    asked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(8))
    # Knowledge-server calls the model made: server, tool, arguments (as sent: redacted).
    consulted: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    item_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    redacted: Mapped[bool] = mapped_column(Boolean)
