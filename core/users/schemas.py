import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from core.users.models import UserRole


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    role: UserRole = UserRole.LAWYER


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: str | None
    role: UserRole
    is_active: bool
    created_at: datetime
