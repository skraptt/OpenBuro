import uuid
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.matters.models import ClientKind, MatterStatus
from core.schemas import PatchModel


class ClientCreate(BaseModel):
    kind: ClientKind
    name: str = Field(min_length=1, max_length=300)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = None
    notes: str | None = None


class ClientUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"kind", "name"})

    kind: ClientKind | None = None
    name: str | None = Field(default=None, min_length=1, max_length=300)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = None
    notes: str | None = None


class ClientRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: ClientKind
    name: str
    email: str | None
    phone: str | None
    address: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class MatterCreate(BaseModel):
    client_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    reference: str | None = Field(default=None, max_length=100)
    pack_id: str | None = Field(default=None, max_length=32)
    file_numbers: dict[str, str] = Field(default_factory=dict)
    court: str | None = Field(default=None, max_length=300)
    region: str | None = Field(default=None, max_length=32)
    court_recess_exempt: bool = False
    notes: str | None = None


class MatterUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset(
        {"title", "status", "file_numbers", "court_recess_exempt"}
    )

    title: str | None = Field(default=None, min_length=1, max_length=300)
    status: MatterStatus | None = None
    reference: str | None = Field(default=None, max_length=100)
    pack_id: str | None = Field(default=None, max_length=32)
    file_numbers: dict[str, str] | None = None
    court: str | None = Field(default=None, max_length=300)
    region: str | None = Field(default=None, max_length=32)
    court_recess_exempt: bool | None = None
    notes: str | None = None


class MatterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    client_id: uuid.UUID
    title: str
    status: MatterStatus
    reference: str | None
    pack_id: str | None
    file_numbers: dict[str, str]
    court: str | None = None
    region: str | None = None
    court_recess_exempt: bool = False
    notes: str | None
    created_at: datetime
    updated_at: datetime


class MatterSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    matter_id: uuid.UUID
    provider: str
    model: str
    language: str
    content: dict[str, Any]
    item_ids: list[str]
    items_until: datetime | None
    redacted: bool
    created_at: datetime
