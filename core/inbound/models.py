import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, String, Text, text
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
    # [{"filename": ..., "content_type": ..., "size": ..., "storage_key": ...}]
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    classification: Mapped[Classification | None] = mapped_column(
        str_enum(Classification, "inbound_classification")
    )
    classification_confidence: Mapped[float | None] = mapped_column(Float)
    matter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matters.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[InboundStatus] = mapped_column(
        str_enum(InboundStatus, "inbound_status"), default=InboundStatus.NEW, index=True
    )
