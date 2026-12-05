import uuid
from datetime import datetime
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.audit.models import ActorKind
from core.proposals import ProposalStatus
from core.schemas import PatchModel


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    due_at: datetime | None = None
    assignee_id: uuid.UUID | None = None
    matter_id: uuid.UUID | None = None
    inbound_item_id: uuid.UUID | None = None
    # True: create as a proposal that someone still has to approve.
    propose: bool = False


class TaskUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"title"})

    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    due_at: datetime | None = None
    assignee_id: uuid.UUID | None = None
    matter_id: uuid.UUID | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str | None
    due_at: datetime | None
    assignee_id: uuid.UUID | None
    matter_id: uuid.UUID | None
    inbound_item_id: uuid.UUID | None
    status: ProposalStatus
    origin: ActorKind
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
