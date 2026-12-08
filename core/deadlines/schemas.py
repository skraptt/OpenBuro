import uuid
from datetime import date, datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.audit.models import ActorKind
from core.proposals import ProposalStatus
from core.schemas import PatchModel


class DeadlineCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    due_date: date
    trigger_date: date | None = None
    pack_id: str | None = Field(default=None, max_length=32)
    rule_id: str | None = Field(default=None, max_length=100)
    matter_id: uuid.UUID | None = None
    inbound_item_id: uuid.UUID | None = None
    # True: create as a proposal that someone still has to approve.
    propose: bool = False


class DeadlineCompute(BaseModel):
    """Compute a deadline from a pack rule (preview, or the input of from-rule)."""

    pack_id: str = Field(max_length=32)
    rule_id: str = Field(max_length=100)
    trigger_date: date
    matter_id: uuid.UUID | None = None
    # These override the matter's settings; without a matter they default to False / None.
    court_recess_exempt: bool | None = None
    region: str | None = Field(default=None, max_length=32)


class DeadlineFromRule(DeadlineCompute):
    inbound_item_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    propose: bool = False


class DeadlineRecompute(BaseModel):
    """Compute a stored deadline again from the real trigger date (e.g. the service date)."""

    trigger_date: date
    # None: keep what the deadline was computed with (or the matter's setting).
    court_recess_exempt: bool | None = None
    region: str | None = Field(default=None, max_length=32)


class DeadlineUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"title", "due_date"})

    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    due_date: date | None = None
    trigger_date: date | None = None
    matter_id: uuid.UUID | None = None


class DeadlineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str | None
    due_date: date
    trigger_date: date | None
    pack_id: str | None
    rule_id: str | None
    computation: dict[str, Any] = Field(default_factory=dict)
    matter_id: uuid.UUID | None
    inbound_item_id: uuid.UUID | None
    status: ProposalStatus
    origin: ActorKind
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
