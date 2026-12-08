import enum
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base, IdMixin, TimestampMixin, str_enum


class UserRole(enum.StrEnum):
    """What a person may decide. Administration is a separate flag (User.is_admin)."""

    LAWYER = "lawyer"  # may approve and reject deadlines
    STAFF = "staff"  # may propose deadlines, not approve them


class User(IdMixin, TimestampMixin, Base):
    """A person working in the firm."""

    __tablename__ = "users"

    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole, "user_role"))
    # Manages users and settings. A lawyer can be an admin too.
    is_admin: Mapped[bool] = mapped_column(default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(default=True)
    # Interface language ("tr", "de", "en"); None: the browser's preference.
    language: Mapped[str | None] = mapped_column(String(8))

    # --- Login ---
    password_hash: Mapped[str | None] = mapped_column(String(300))  # argon2; None: cannot log in
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default="false")
    # TOTP secret, encrypted with OPENBURO_SECRET_KEY (core.auth.crypto). Two-factor login
    # is mandatory: a user without it is sent to enrolment after the password step.
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Last accepted TOTP time step: a code cannot be used twice.
    totp_last_counter: Mapped[int | None] = mapped_column(BigInteger)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
