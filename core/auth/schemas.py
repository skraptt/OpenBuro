import uuid

from pydantic import BaseModel, Field

from core.auth.models import SessionStage
from core.users.models import UserRole


class SetupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(max_length=1000)
    role: UserRole = UserRole.LAWYER


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1000)


class CodeRequest(BaseModel):
    code: str = Field(max_length=64)


class PasswordChange(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


class AuthUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    role: UserRole
    is_admin: bool
    must_change_password: bool


class AuthState(BaseModel):
    """What the client must do next. ``csrf_token`` goes into X-CSRF-Token."""

    setup_needed: bool
    stage: SessionStage | None = None
    csrf_token: str | None = None
    user: AuthUser | None = None


class EnrolmentStart(BaseModel):
    uri: str
    qr_svg: str
    secret: str


class RecoveryCodes(BaseModel):
    """Shown once. Store them somewhere safe, away from the phone."""

    recovery_codes: list[str]
