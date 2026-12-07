from datetime import date
from typing import Any

from sqlalchemy import Date, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin
from core.proposals import ProposalMixin


class Deadline(IdMixin, TimestampMixin, ProposalMixin, Base):
    """A procedural deadline, entered by hand or computed from a pack rule."""

    __tablename__ = "deadlines"

    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    # Last day on which the act can be performed.
    due_date: Mapped[date] = mapped_column(Date, index=True)
    # The event that started the period (e.g. date of service / tebliğ).
    trigger_date: Mapped[date | None] = mapped_column(Date)
    # The pack rule that produced this deadline, e.g. pack_id="tr", rule_id="hmk.istinaf".
    pack_id: Mapped[str | None] = mapped_column(String(32))
    rule_id: Mapped[str | None] = mapped_column(String(100))
    # How a computed deadline was reached: steps and warnings (DeadlineComputation), plus
    # the service date estimate when the trigger date was guessed. Empty if entered by hand.
    computation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
