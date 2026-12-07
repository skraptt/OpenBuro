import enum
import uuid

from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin, str_enum


class ClientKind(enum.StrEnum):
    PERSON = "person"
    ORGANIZATION = "organization"


class MatterStatus(enum.StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    ARCHIVED = "archived"


class Client(IdMixin, TimestampMixin, Base):
    __tablename__ = "clients"

    kind: Mapped[ClientKind] = mapped_column(str_enum(ClientKind, "client_kind"))
    name: Mapped[str] = mapped_column(String(300), index=True)
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class Matter(IdMixin, TimestampMixin, Base):
    __tablename__ = "matters"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[MatterStatus] = mapped_column(
        str_enum(MatterStatus, "matter_status"), default=MatterStatus.OPEN
    )
    # The firm's own reference for the matter.
    reference: Mapped[str | None] = mapped_column(String(100))
    # Jurisdiction pack that governs this matter's deadlines, e.g. "tr".
    pack_id: Mapped[str | None] = mapped_column(String(32))
    # Official file numbers, keyed by a pack-defined kind, e.g. {"esas": "2026/123"}.
    file_numbers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    # The court seized of the matter, and the region whose holidays apply to it
    # (pack-defined, e.g. a German Land "BY"). Both are optional.
    court: Mapped[str | None] = mapped_column(String(300))
    region: Mapped[str | None] = mapped_column(String(32))
    # Not subject to the court recess (TR: HMK m. 103 matters, detained defendants, ...).
    court_recess_exempt: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    notes: Mapped[str | None] = mapped_column(Text)
