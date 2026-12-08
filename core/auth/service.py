"""Login: password, mandatory two-factor (TOTP or recovery code), sessions.

Flow:
    first run   setup()                 → creates the first admin, session stage ENROL
    login       login()                 → stage PASSWORD (2FA set up) or ENROL (not yet)
    2FA         verify_totp() / use_recovery_code()           PASSWORD → FULL
    enrolment   start_enrolment() + confirm_enrolment()       ENROL → FULL, recovery codes

Every outcome is written to the audit log (never the password or a code). Messages
returned to the client never say whether an e-mail address exists.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.auth import crypto
from core.auth.models import AuthSession, RecoveryCode, SessionStage
from core.config import Settings
from core.errors import ConflictError, DomainError, ForbiddenError
from core.users.models import User, UserRole

LAST_SEEN_RESOLUTION = timedelta(minutes=1)
SETUP_LOCK_ID = 0x0B0B_5E70  # arbitrary, unique to the first-run setup


class AuthError(DomainError):
    """Login failed. The message is safe to show and reveals nothing about accounts."""


class LockedError(AuthError):
    pass


class PasswordPolicyError(DomainError):
    """A new password is too weak."""


@dataclass(frozen=True)
class NewSession:
    token: str  # goes into the cookie; never stored
    session: AuthSession


def _now() -> datetime:
    return datetime.now(UTC)


def _client(ip: str | None, user_agent: str | None) -> dict[str, str | None]:
    return {"ip": (ip or "")[:64] or None, "user_agent": (user_agent or "")[:300] or None}


def _open_session(
    session: Session,
    settings: Settings,
    user: User,
    stage: SessionStage,
    ip: str | None,
    user_agent: str | None,
) -> NewSession:
    token = crypto.new_token()
    now = _now()
    auth = AuthSession(
        token_hash=crypto.sha256(token),
        user_id=user.id,
        stage=stage,
        csrf_token=crypto.new_token(),
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_max_hours),
        **_client(ip, user_agent),
    )
    session.add(auth)
    session.flush()
    return NewSession(token, auth)


# --- First run -------------------------------------------------------------------------------


def needs_setup(session: Session) -> bool:
    return session.scalar(select(User.id).limit(1)) is None


def setup(
    session: Session,
    settings: Settings,
    *,
    name: str,
    email: str,
    password: str,
    role: UserRole,
    ip: str | None = None,
    user_agent: str | None = None,
) -> NewSession:
    """Create the first user (an admin). Only possible while there are no users at all."""
    # Serialize concurrent first-run requests: only one may create the first admin.
    session.execute(select(func.pg_advisory_xact_lock(SETUP_LOCK_ID)))
    if not needs_setup(session):
        raise ConflictError("setup is already done")
    problem = crypto.password_problem(password)
    if problem:
        raise PasswordPolicyError(problem)
    user = User(
        name=name,
        email=email.strip().lower(),
        role=role,
        is_admin=True,
        password_hash=crypto.hash_password(password),
    )
    session.add(user)
    session.flush()
    record(session, Actor.system(), "user.create", "user", user.id, {"setup": True})
    new = _open_session(session, settings, user, SessionStage.ENROL, ip, user_agent)
    session.commit()
    return new


# --- Password step ---------------------------------------------------------------------------


def _check_lock(user: User) -> None:
    if user.locked_until and user.locked_until > _now():
        raise LockedError("too many failed attempts: try again later")


def _register_failure(session: Session, settings: Settings, user: User, step: str) -> None:
    user.failed_logins += 1
    detail: dict[str, object] = {"step": step, "failures": user.failed_logins}
    if user.failed_logins >= settings.login_max_failures:
        user.locked_until = _now() + timedelta(minutes=settings.login_lock_minutes)
        user.failed_logins = 0
        detail["locked"] = True
    record(session, Actor.system(), "auth.login_failed", "user", user.id, detail)
    session.commit()


def login(
    session: Session,
    settings: Settings,
    *,
    email: str,
    password: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> NewSession:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    ok = crypto.verify_password(user.password_hash if user else None, password)
    if user is None or not user.is_active:
        raise AuthError("wrong e-mail address or password")
    _check_lock(user)
    if not ok:
        _register_failure(session, settings, user, "password")
        raise AuthError("wrong e-mail address or password")
    stage = SessionStage.PASSWORD if user.totp_enabled else SessionStage.ENROL
    new = _open_session(session, settings, user, stage, ip, user_agent)
    record(session, Actor.user(user.id), "auth.password_ok", "user", user.id, {"next": stage})
    session.commit()
    return new


# --- Second factor ---------------------------------------------------------------------------


def _complete(session: Session, auth: AuthSession, user: User, method: str) -> None:
    user.failed_logins = 0
    user.locked_until = None
    auth.stage = SessionStage.FULL
    record(session, Actor.user(user.id), "auth.login", "user", user.id, {"method": method})
    session.commit()


def verify_totp(
    session: Session, settings: Settings, auth: AuthSession, user: User, code: str
) -> None:
    if auth.stage is not SessionStage.PASSWORD:
        raise ConflictError("no code is expected for this session")
    _check_lock(user)
    secret = _secret(settings, user)
    counter = crypto.totp_match(secret, code, user.totp_last_counter) if secret else None
    if counter is None:
        _register_failure(session, settings, user, "totp")
        raise AuthError("wrong code")
    user.totp_last_counter = counter
    _complete(session, auth, user, "totp")


def use_recovery_code(
    session: Session, settings: Settings, auth: AuthSession, user: User, code: str
) -> None:
    if auth.stage is not SessionStage.PASSWORD:
        raise ConflictError("no code is expected for this session")
    _check_lock(user)
    wanted = crypto.sha256(crypto.normalize_recovery_code(code))
    match = session.scalar(
        select(RecoveryCode).where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == wanted,
            RecoveryCode.used_at.is_(None),
        )
    )
    if match is None:
        _register_failure(session, settings, user, "recovery")
        raise AuthError("wrong code")
    match.used_at = _now()
    left = len(_unused_codes(session, user)) - 1
    record(session, Actor.user(user.id), "auth.recovery_code_used", "user", user.id, {"left": left})
    _complete(session, auth, user, "recovery")


def _unused_codes(session: Session, user: User) -> list[RecoveryCode]:
    stmt = select(RecoveryCode).where(
        RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None)
    )
    return list(session.scalars(stmt))


def _secret(settings: Settings, user: User) -> str | None:
    if not user.totp_secret_enc:
        return None
    return crypto.SecretBox(settings.secret_key.get_secret_value()).decrypt(user.totp_secret_enc)


# --- Enrolment -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Enrolment:
    uri: str
    qr_svg: str
    secret: str  # shown for manual entry in the authenticator app


def start_enrolment(
    session: Session, settings: Settings, auth: AuthSession, user: User
) -> Enrolment:
    """A new TOTP secret for the user (replaces an unconfirmed one)."""
    if auth.stage is not SessionStage.ENROL:
        raise ConflictError("two-factor login is already set up")
    secret = crypto.new_totp_secret()
    box = crypto.SecretBox(settings.secret_key.get_secret_value())
    user.totp_secret_enc = box.encrypt(secret)
    user.totp_enabled = False
    session.commit()
    uri = crypto.totp_uri(secret, user.email or user.name)
    return Enrolment(uri=uri, qr_svg=crypto.totp_qr_svg(uri), secret=secret)


def current_enrolment(
    session: Session, settings: Settings, auth: AuthSession, user: User
) -> Enrolment:
    """The enrolment in progress (same secret on a page reload), or a new one."""
    secret = None if user.totp_enabled else _secret(settings, user)
    if secret is None:
        return start_enrolment(session, settings, auth, user)
    if auth.stage is not SessionStage.ENROL:
        raise ConflictError("two-factor login is already set up")
    uri = crypto.totp_uri(secret, user.email or user.name)
    return Enrolment(uri=uri, qr_svg=crypto.totp_qr_svg(uri), secret=secret)


def confirm_enrolment(
    session: Session, settings: Settings, auth: AuthSession, user: User, code: str
) -> list[str]:
    """Check the first code; turn two-factor login on. Returns the recovery codes (once)."""
    if auth.stage is not SessionStage.ENROL:
        raise ConflictError("two-factor login is already set up")
    secret = _secret(settings, user)
    if secret is None:
        raise ConflictError("start the setup first")
    counter = crypto.totp_match(secret, code, None)
    if counter is None:
        _register_failure(session, settings, user, "enrol")
        raise AuthError("wrong code")
    user.totp_enabled = True
    user.totp_last_counter = counter
    for old in _unused_codes(session, user):
        session.delete(old)
    codes = crypto.new_recovery_codes()
    for code_ in codes:
        session.add(
            RecoveryCode(
                user_id=user.id, code_hash=crypto.sha256(crypto.normalize_recovery_code(code_))
            )
        )
    record(session, Actor.user(user.id), "auth.totp_enabled", "user", user.id)
    _complete(session, auth, user, "enrolment")
    return codes


# --- Sessions --------------------------------------------------------------------------------


def resolve(session: Session, settings: Settings, token: str | None) -> AuthSession | None:
    """The live session for a cookie token, or None (unknown, expired, idle or revoked)."""
    if not token:
        return None
    auth = session.get(AuthSession, crypto.sha256(token))
    if auth is None or auth.revoked_at is not None:
        return None
    now = _now()
    idle = timedelta(minutes=settings.session_idle_minutes)
    if auth.expires_at <= now or auth.last_seen_at + idle <= now:
        return None
    if now - auth.last_seen_at >= LAST_SEEN_RESOLUTION:
        auth.last_seen_at = now
        session.commit()
    return auth


def logout(session: Session, auth: AuthSession) -> None:
    auth.revoked_at = _now()
    record(session, Actor.user(auth.user_id), "auth.logout", "user", auth.user_id)
    session.commit()


def revoke_all(session: Session, user_id: uuid.UUID, except_hash: str | None = None) -> None:
    stmt = (
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=_now())
    )
    if except_hash is not None:
        stmt = stmt.where(AuthSession.token_hash != except_hash)
    session.execute(stmt)


def change_password(
    session: Session, auth: AuthSession, user: User, current: str, new: str
) -> None:
    if not crypto.verify_password(user.password_hash, current):
        raise AuthError("the current password is wrong")
    problem = crypto.password_problem(new)
    if problem:
        raise PasswordPolicyError(problem)
    user.password_hash = crypto.hash_password(new)
    user.must_change_password = False
    revoke_all(session, user.id, except_hash=auth.token_hash)
    record(session, Actor.user(user.id), "auth.password_changed", "user", user.id)
    session.commit()


# --- Administration --------------------------------------------------------------------------


def set_initial_password(session: Session, admin: User, user: User, password: str) -> None:
    """An admin sets a one-time password; the user must change it after logging in."""
    if not admin.is_admin:
        raise ForbiddenError("only an admin can set passwords")
    problem = crypto.password_problem(password)
    if problem:
        raise PasswordPolicyError(problem)
    user.password_hash = crypto.hash_password(password)
    user.must_change_password = True
    user.failed_logins = 0
    user.locked_until = None
    revoke_all(session, user.id)
    record(session, Actor.user(admin.id), "auth.password_set", "user", user.id)
    session.commit()


def reset_two_factor(session: Session, admin: User, user: User) -> None:
    """For a lost phone: the user sets up two-factor login again at the next login."""
    if not admin.is_admin:
        raise ForbiddenError("only an admin can reset two-factor login")
    user.totp_secret_enc = None
    user.totp_enabled = False
    user.totp_last_counter = None
    for code in _unused_codes(session, user):
        session.delete(code)
    revoke_all(session, user.id)
    record(session, Actor.user(admin.id), "auth.totp_reset", "user", user.id)
    session.commit()
