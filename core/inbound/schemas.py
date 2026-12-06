import uuid
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.inbound.models import Channel, Classification, InboundStatus, LinkMethod
from core.schemas import PatchModel


class Attachment(BaseModel):
    filename: str = Field(max_length=500)
    content_type: str | None = Field(default=None, max_length=200)
    size: int | None = Field(default=None, ge=0)
    # Where the file lives in the firm's storage (see core/storage.py).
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
    attachment_text: str | None = None
    message_id: str | None = None
    in_reply_to: str | None = None
    references: list[str] = Field(default_factory=list)
    classification: Classification | None
    classification_confidence: float | None
    summary: str | None = None
    extracted: dict[str, Any] = Field(default_factory=dict)
    matter_id: uuid.UUID | None
    suggested_matter_id: uuid.UUID | None = None
    link_method: LinkMethod | None = None
    status: InboundStatus
    processed_at: datetime | None = None
    attempts: int = 0
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime
