import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin, str_enum


class Channel(enum.StrEnum):
    EMAIL = "email"
    PACK_SOURCE = "pack_source"  # an official channel provided by a jurisdiction pack
    UPLOAD = "upload"
    PHONE_NOTE = "phone_note"
    MANUAL = "manual"


class Classification(enum.StrEnum):
    NEW_CLIENT_INQUIRY = "new_client_inquiry"
    EXISTING_MATTER = "existing_matter"
    CONTAINS_DEADLINE = "contains_deadline"
    OFFICIAL_NOTICE = "official_notice"
    SPAM = "spam"
    OTHER = "other"


class InboundStatus(enum.StrEnum):
    NEW = "new"
    CLASSIFIED = "classified"
    LINKED = "linked"
    ACTIONED = "actioned"
    ARCHIVED = "archived"
    FAILED = "failed"  # the pipeline gave up after repeated errors; see last_error


class LinkMethod(enum.StrEnum):
    """How an item got its matter_id (or its suggested_matter_id)."""

    USER = "user"  # set by hand
    THREAD = "thread"  # reply in a conversation already linked to the matter
    FILE_NUMBER = "file_number"  # exact official file number match
    CLIENT_EMAIL = "client_email"  # sender is a client with exactly one open matter
    SUGGESTION = "suggestion"  # an uncertain match, confirmed by a user


# Methods the pipeline applies on its own; the lawyer can undo them (link/reject).
AUTO_LINK_METHODS = frozenset({LinkMethod.THREAD, LinkMethod.FILE_NUMBER, LinkMethod.CLIENT_EMAIL})


class InboundItem(IdMixin, TimestampMixin, Base):
    """Anything that arrives at the firm, normalized into one shape (see CLAUDE.md §3)."""

    __tablename__ = "inbound_items"
    __table_args__ = (
        # The same message from the same origin is stored only once.
        Index(
            "uq_inbound_items_origin",
            "channel",
            "source",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        # The worker's queue: items that still have to go through the pipeline.
        Index(
            "ix_inbound_items_pending",
            "next_attempt_at",
            postgresql_where=text("processed_at IS NULL AND status NOT IN ('failed', 'archived')"),
        ),
    )

    channel: Mapped[Channel] = mapped_column(str_enum(Channel, "inbound_channel"))
    # Finer-grained origin, e.g. "tr.e-tebligat" for a pack source or a mailbox name.
    source: Mapped[str | None] = mapped_column(String(100))
    # Identifier in the originating system (message id, notification id), for de-duplication.
    external_id: Mapped[str | None] = mapped_column(String(500))
    sender: Mapped[str | None] = mapped_column(String(500))
    subject: Mapped[str | None] = mapped_column(String(1000))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    body_text: Mapped[str | None] = mapped_column(Text)
    # [{"filename", "content_type", "size", "storage_key", "text_status"}]
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Text extracted from attachments (PDFs with a text layer), for search and classification.
    attachment_text: Mapped[str | None] = mapped_column(Text)

    # E-mail conversation headers, for linking replies to the matter of their thread.
    message_id: Mapped[str | None] = mapped_column(String(500), index=True)
    in_reply_to: Mapped[str | None] = mapped_column(String(500))
    references: Mapped[list[str]] = mapped_column(JSONB, default=list)

    classification: Mapped[Classification | None] = mapped_column(
        str_enum(Classification, "inbound_classification")
    )
    classification_confidence: Mapped[float | None] = mapped_column(Float)
    summary: Mapped[str | None] = mapped_column(Text)
    # What the pipeline found: file numbers, deadline mentions, pack hints, ... (no decisions).
    extracted: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    matter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matters.id", ondelete="SET NULL"), index=True
    )
    # An uncertain match that waits for a lawyer to confirm or reject it.
    suggested_matter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matters.id", ondelete="SET NULL"), index=True
    )
    link_method: Mapped[LinkMethod | None] = mapped_column(str_enum(LinkMethod, "link_method"))

    status: Mapped[InboundStatus] = mapped_column(
        str_enum(InboundStatus, "inbound_status"), default=InboundStatus.NEW, index=True
    )
    # Pipeline bookkeeping.
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Error type and a short message; never message content.
    last_error: Mapped[str | None] = mapped_column(String(500))


class MailboxCursor(Base):
    """Where mailbox polling stopped: the last UID seen under a given UIDVALIDITY."""

    __tablename__ = "mailbox_cursors"

    source: Mapped[str] = mapped_column(String(100), primary_key=True)
    # IMAP UIDs and UIDVALIDITY are unsigned 32-bit numbers: too big for INTEGER.
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    last_uid: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
