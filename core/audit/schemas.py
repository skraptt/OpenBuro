import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from core.audit.models import ActorKind


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    actor_kind: ActorKind
    actor_user_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    model: str | None
    detail: dict[str, Any]
