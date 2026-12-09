"""Administration (admins only): users, system status and the audit log."""

import os
import shutil
import tomllib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, Form, Query
from fastapi.responses import Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from core.api.deps import CsrfDep
from core.apitokens.models import ApiToken
from core.audit import service as audit_service
from core.audit.models import AuditEvent
from core.audit.service import Actor
from core.auth import service as auth_service
from core.auth.service import PasswordPolicyError
from core.config import REPO_ROOT, Settings
from core.errors import ConflictError, ForbiddenError
from core.inbound.models import InboundItem, InboundStatus, MailboxCursor
from core.ops import backup
from core.packs.loader import LoadedPack
from core.users import service as users
from core.users.models import User, UserRole
from core.users.schemas import UserCreate, UserUpdate
from core.web.context import Page, PageContext, redirect
from core.web.forms import text_or_none

router = APIRouter(include_in_schema=False)

AUDIT_PAGE = 100
# Error keys a redirect may carry back to the user page (anything else is ignored).
USER_PAGE_ERRORS = frozenset(
    {
        "admin.error.form",
        "admin.error.last_admin",
        "admin.error.no_email",
        "auth.error.weak_password",
    }
)
Short = Annotated[str, Form(max_length=300)]
FormError = tuple[str, dict[str, str]]


def admin_page(page: Page) -> PageContext:
    if page.user is None or not page.user.is_admin:
        raise ForbiddenError("only an admin can open the administration")
    return page


Admin = Annotated[PageContext, Depends(admin_page)]


def _actor(page: PageContext) -> Actor:
    assert page.user is not None
    return Actor.user(page.user.id, role=page.user.role.value)


@router.get("/admin")
def admin_home(page: Admin) -> Response:
    return redirect(page.request, "/admin/users")


# --- Users -------------------------------------------------------------------------------


def _users_page(
    page: PageContext,
    *,
    values: dict[str, Any] | None = None,
    error: FormError | None = None,
    done: str | None = None,
    status_code: int = 200,
) -> Response:
    return page.render(
        "admin/users.html",
        status_code=status_code,
        users=users.list_users(page.session),
        v=values or {"name": "", "email": "", "role": "lawyer", "is_admin": False},
        error=error,
        done=done,
        roles=[r.value for r in UserRole],
    )


@router.get("/admin/users")
def users_list(page: Admin, done: str | None = None) -> Response:
    return _users_page(page, done=done)


@router.post("/admin/users")
def create_user(
    page: Admin,
    _: CsrfDep,
    name: Short = "",
    email: Short = "",
    role: Short = "lawyer",
    is_admin: Annotated[bool, Form()] = False,
    initial_password: Annotated[str, Form(max_length=1000)] = "",
) -> Response:
    shown = {"name": name, "email": email, "role": role, "is_admin": is_admin}
    if not name.strip() or role not in {r.value for r in UserRole}:
        return _users_page(page, values=shown, error=("admin.error.form", {}), status_code=422)
    data = UserCreate(
        name=name.strip(),
        email=text_or_none(email),
        role=UserRole(role),
        is_admin=is_admin,
        initial_password=initial_password or None,
    )
    # The service checks the e-mail address and the password before changing anything.
    try:
        user = users.create_user(page.session, data, _actor(page))
    except PasswordPolicyError:
        weak: FormError = ("auth.error.weak_password", {})
        return _users_page(page, values=shown, error=weak, status_code=422)
    except ConflictError:
        taken: FormError = ("admin.error.email_taken", {})
        return _users_page(page, values=shown, error=taken, status_code=409)
    return redirect(page.request, f"/admin/users/{user.id}?done=user_created")


@router.get("/admin/users/{user_id}")
def user_detail(
    page: Admin,
    user_id: uuid.UUID,
    done: str | None = None,
    error: Annotated[str | None, Query(max_length=60)] = None,
) -> Response:
    user = users.get_user(page.session, user_id)
    events = audit_service.list_events(
        page.session, entity_type="user", entity_id=user.id, limit=20
    )
    return page.render(
        "admin/user.html",
        u=user,
        events=events,
        roles=[r.value for r in UserRole],
        done=done,
        error=error if error in USER_PAGE_ERRORS else None,
        is_self=page.user is not None and page.user.id == user.id,
    )


def _back(page: PageContext, user_id: uuid.UUID, **query: str) -> Response:
    params = "&".join(f"{k}={v}" for k, v in query.items())
    return redirect(page.request, f"/admin/users/{user_id}?{params}")


@router.post("/admin/users/{user_id}")
def update_user(
    page: Admin,
    _: CsrfDep,
    user_id: uuid.UUID,
    name: Short = "",
    role: Short = "lawyer",
    is_admin: Annotated[bool, Form()] = False,
    is_active: Annotated[bool, Form()] = False,
) -> Response:
    if not name.strip() or role not in {r.value for r in UserRole}:
        return _back(page, user_id, error="admin.error.form")
    data = UserUpdate(
        name=name.strip(), role=UserRole(role), is_admin=is_admin, is_active=is_active
    )
    try:
        users.update_user(page.session, user_id, data, _actor(page))
    except ConflictError:
        return _back(page, user_id, error="admin.error.last_admin")
    return _back(page, user_id, done="saved")


@router.post("/admin/users/{user_id}/password")
def set_password(
    page: Admin,
    _: CsrfDep,
    user_id: uuid.UUID,
    password: Annotated[str, Form(max_length=1000)],
) -> Response:
    assert page.user is not None
    user = users.get_user(page.session, user_id)
    if not user.email:
        return _back(page, user_id, error="admin.error.no_email")
    try:
        auth_service.set_initial_password(page.session, page.user, user, password)
    except PasswordPolicyError:
        return _back(page, user_id, error="auth.error.weak_password")
    return _back(page, user_id, done="password_set")


@router.post("/admin/users/{user_id}/reset-2fa")
def reset_two_factor(page: Admin, _: CsrfDep, user_id: uuid.UUID) -> Response:
    assert page.user is not None
    auth_service.reset_two_factor(page.session, page.user, users.get_user(page.session, user_id))
    return _back(page, user_id, done="totp_reset")


# --- System status -----------------------------------------------------------------------


@dataclass
class Check:
    key: str  # translation key of the label
    value: str
    level: str = "ok"  # ok / warning / error
    note: str | None = None  # translation key of an explanation


def _version() -> str:
    try:
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))
        return str(data["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "?"


def _expected_revision() -> str | None:
    try:
        script = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
        return script.get_current_head()
    except Exception:
        return None


def _disk_check(storage_dir: Path) -> Check:
    """Free space where attachments are stored. The folder is created with the first file."""
    existing = storage_dir
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    if not os.access(existing, os.W_OK):
        return Check("system.disk", str(storage_dir), "error", "system.note.storage")
    usage = shutil.disk_usage(existing)
    free = usage.free / usage.total if usage.total else 1.0
    low = free <= 0.1
    return Check(
        "system.disk",
        f"{usage.free / 1e9:.1f} GB ({free:.0%})",
        "warning" if low else "ok",
        "system.note.disk" if low else None,
    )


BACKUP_STALE = timedelta(hours=26)


def _backup_check(session: Session, settings: Settings, now: datetime, fmt: Any) -> Check:
    """The latest nightly backup, from the audit log (core/ops/backup.py)."""
    last = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action.in_((backup.AUDIT_OK, backup.AUDIT_FAILED)))
        .order_by(AuditEvent.created_at.desc())
        .limit(1)
    ).first()
    if last is None:
        return Check("system.backup", "—", "warning", "system.note.backup_none")
    when = fmt.datetime(last.created_at)
    if last.action == backup.AUDIT_FAILED:
        return Check("system.backup", when, "error", "system.note.backup_failed")
    size = f"{int(last.detail.get('bytes', 0)) / 1e6:.1f} MB"
    if now - last.created_at > BACKUP_STALE:
        return Check("system.backup", f"{when} · {size}", "warning", "system.note.backup_stale")
    return Check("system.backup", f"{when} · {size}", "ok", None)


def _status(page: PageContext) -> dict[str, Any]:
    session, settings, fmt = page.session, page.settings, page.fmt
    now = datetime.now(UTC)
    checks: list[Check] = [Check("system.version", _version())]

    revision = session.scalar(text("SELECT version_num FROM alembic_version"))
    expected = _expected_revision()
    checks.append(
        Check(
            "system.database",
            revision or "—",
            "ok" if revision == expected else "warning",
            None if revision == expected else "system.note.migrate",
        )
    )

    # Mailbox and pipeline.
    if settings.imap_host:
        cursor = session.get(MailboxCursor, settings.imap_source)
        stale = cursor is None or now - cursor.updated_at > timedelta(
            seconds=max(3 * settings.imap_poll_seconds, 600)
        )
        checks.append(
            Check(
                "system.mailbox",
                f"{settings.imap_user} · {settings.imap_folder} · "
                + (fmt.datetime(cursor.updated_at) if cursor else "—"),
                "warning" if stale else "ok",
                "system.note.worker" if stale else None,
            )
        )
    else:
        checks.append(Check("system.mailbox", "—", "warning", "system.note.no_mailbox"))
    counts = dict(
        session.execute(select(InboundItem.status, func.count()).group_by(InboundItem.status)).all()
    )
    waiting = counts.get(InboundStatus.NEW, 0)
    oldest = session.scalar(
        select(func.min(InboundItem.received_at)).where(InboundItem.status == InboundStatus.NEW)
    )
    slow = oldest is not None and now - oldest > timedelta(minutes=30)
    checks.append(
        Check(
            "system.queue",
            str(waiting),
            "warning" if slow else "ok",
            "system.note.worker" if slow else None,
        )
    )
    failed = counts.get(InboundStatus.FAILED, 0)
    checks.append(
        Check(
            "system.failed",
            str(failed),
            "warning" if failed else "ok",
            "system.note.failed" if failed else None,
        )
    )

    # AI: which provider, and whether client data may leave the server.
    provider = settings.ai_provider
    external = provider in ("anthropic", "openai") and not settings.ai_base_url
    ai_value: str = provider if provider != "none" else "—"
    if settings.ai_model:
        ai_value += f" · {settings.ai_model}"
    checks.append(
        Check(
            "system.ai",
            ai_value,
            "warning" if external and not settings.ai_redact else "ok",
            "system.note.external_ai"
            if external
            else ("system.note.no_ai" if provider == "none" else None),
        )
    )

    # Security.
    checks.append(
        Check(
            "system.cookie",
            "HTTPS" if settings.cookie_secure else "HTTP",
            "ok" if settings.cookie_secure else "warning",
            None if settings.cookie_secure else "system.note.cookie",
        )
    )
    active = (
        session.scalar(select(func.count()).where(User.is_active, User.password_hash.is_not(None)))
        or 0
    )
    enrolled = session.scalar(select(func.count()).where(User.is_active, User.totp_enabled)) or 0
    checks.append(
        Check(
            "system.two_factor",
            f"{enrolled} / {active}",
            "ok" if enrolled >= active else "warning",
            None if enrolled >= active else "system.note.two_factor",
        )
    )

    checks.append(_backup_check(session, settings, now, fmt))
    active_tokens = (
        session.scalar(
            select(func.count()).where(ApiToken.revoked_at.is_(None), ApiToken.expires_at > now)
        )
        or 0
    )
    if settings.mcp_enabled:
        checks.append(
            Check(
                "system.mcp",
                f"/mcp · {active_tokens}",
                "ok" if settings.mcp_redact else "warning",
                "system.note.mcp_on" if settings.mcp_redact else "system.note.mcp_unredacted",
            )
        )
    else:
        checks.append(Check("system.mcp", "—", "ok", "system.note.mcp_off"))
    checks.append(_disk_check(settings.storage_dir))

    packs: dict[str, LoadedPack] = page.request.app.state.packs
    pack_rows = [
        {
            "id": pid,
            "name": loaded.manifest.name,
            "version": loaded.manifest.version,
            "rules": len(rules := loaded.pack.deadline_rules()),
            "verified": sum(1 for r in rules if r.verified_by),
        }
        for pid, loaded in packs.items()
    ]
    return {"checks": checks, "packs": pack_rows, "timezone": settings.timezone}


@router.get("/admin/system")
def system_status(page: Admin) -> Response:
    return page.render("admin/system.html", **_status(page))


@router.get("/admin/audit")
def audit_log(
    page: Admin,
    offset: Annotated[int, Query(ge=0)] = 0,
    entity_type: Annotated[str | None, Query(max_length=50)] = None,
) -> Response:
    events = list(
        page.session.scalars(
            select(AuditEvent)
            .where(*([AuditEvent.entity_type == entity_type] if entity_type else []))
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id)
            .offset(offset)
            .limit(AUDIT_PAGE + 1)
        )
    )
    user_ids = {e.actor_user_id for e in events if e.actor_user_id}
    names = (
        dict(page.session.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all())
        if user_ids
        else {}
    )
    types = list(
        page.session.scalars(
            select(AuditEvent.entity_type).distinct().order_by(AuditEvent.entity_type)
        )
    )
    return page.render(
        "admin/audit.html",
        events=events[:AUDIT_PAGE],
        has_more=len(events) > AUDIT_PAGE,
        offset=offset,
        page_size=AUDIT_PAGE,
        names=names,
        entity_type=entity_type,
        types=types,
    )
