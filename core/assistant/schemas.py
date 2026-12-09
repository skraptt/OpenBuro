import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ReplyDraftCreate(BaseModel):
    instruction: str | None = Field(default=None, max_length=2000)
    # "auto": the language of the incoming message.
    language: Literal["auto", "tr", "de", "en"] = "auto"


class ReplyDraftRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    inbound_item_id: uuid.UUID
    provider: str
    model: str
    language: str
    instruction: str | None
    subject: str
    body: str
    notes: list[str]
    redacted: bool
    edited: bool
    created_at: datetime
    updated_at: datetime


class MatterQuestionCreate(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class MatterQuestionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    matter_id: uuid.UUID
    question: str
    answer: str
    provider: str
    model: str
    language: str
    consulted: list[dict[str, Any]]
    redacted: bool
    created_at: datetime
