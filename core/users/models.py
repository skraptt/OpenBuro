import enum

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin, str_enum


class UserRole(enum.StrEnum):
    LAWYER = "lawyer"
    STAFF = "staff"
    ADMIN = "admin"


class User(IdMixin, TimestampMixin, Base):
    """A person working in the firm. M1 has no login; users exist so the audit log knows *who*."""

    __tablename__ = "users"

    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole, "user_role"))
    is_active: Mapped[bool] = mapped_column(default=True)
