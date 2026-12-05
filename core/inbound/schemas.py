import uuid
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.inbound.models import Channel, Classification, InboundStatus
from core.schemas import PatchModel


class Attachment(BaseModel):
    filename: str = Field(max_length=500)
    content_type: str | None = Field(default=None, max_length=200)
    size: int | None = Field(default=None, ge=0)
    # Where the file lives in the firm's storage; file storage itself arrives with M2.
    storage_key: str | None = Field(default=None, max_length=1000)


class InboundItemCreate(BaseModel):
    channel: Channel
    source: str | None = Field(default=None, max_length=100)
    external_id: str | None = Field(default=None, max_length=500)
    sender: str | None = Field(default=None, max_length=500)
    subject: str | None = Field(default=None, max_length=1000)
    received_at: datetime
    body_text: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)
    matter_id: uuid.UUID | None = None


class InboundItemUpdate(PatchModel):
    """Manual triage. In M2 the inbound pipeline fills these automatically."""

    required_fields: ClassVar[frozenset[str]] = frozenset({"status"})

    classification: Classification | None = None
    classification_confidence: float | None = Field(default=None, ge=0, le=1)
    matter_id: uuid.UUID | None = None
    status: InboundStatus | None = None


class InboundItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: Channel
    source: str | None
    external_id: str | None
    sender: str | None
    subject: str | None
    received_at: datetime
    body_text: str | None
    attachments: list[dict[str, Any]]
    classification: Classification | None
    classification_confidence: float | None
    matter_id: uuid.UUID | None
    status: InboundStatus
    created_at: datetime
    updated_at: datetime
