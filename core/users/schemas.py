import uuid
from datetime import datetime
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from core.schemas import PatchModel
from core.users.models import UserRole


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    role: UserRole = UserRole.LAWYER
    is_admin: bool = False
    # A one-time password the user must change after the first login. Without one the
    # user exists (e.g. for the audit log) but cannot log in.
    initial_password: str | None = Field(default=None, max_length=1000)


class UserUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"name", "role", "is_admin", "is_active"})

    name: str | None = Field(default=None, min_length=1, max_length=200)
    role: UserRole | None = None
    is_admin: bool | None = None
    is_active: bool | None = None


class InitialPassword(BaseModel):
    password: str = Field(max_length=1000)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: str | None
    role: UserRole
    is_admin: bool
    is_active: bool
    totp_enabled: bool
    must_change_password: bool
    created_at: datetime
