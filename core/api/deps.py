"""Shared FastAPI dependencies: database session, login, CSRF, roles, paging, packs.

Login (M4): a browser session cookie, set by the /auth endpoints after the password
AND a second factor. Requests that change something must also send the session's CSRF
token in the ``X-CSRF-Token`` header (or a ``csrf_token`` form field).
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from core.ai.base import LLMProvider
from core.audit.service import Actor
from core.auth import service as auth_service
from core.auth.crypto import same
from core.auth.models import AuthSession, SessionStage
from core.config import Settings
from core.db import get_session
from core.packs.loader import LoadedPack
from core.users.models import User, UserRole

SESSION_COOKIE = "openburo_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Reachable with a session that is not FULL yet, or whose password must be changed.
AUTH_PATHS = ("/auth/",)

SessionDep = Annotated[Session, Depends(get_session)]


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_app_settings)]


def optional_auth_session(
    request: Request, session: SessionDep, settings: SettingsDep
) -> AuthSession | None:
    return auth_service.resolve(session, settings, request.cookies.get(SESSION_COOKIE))


OptionalAuthDep = Annotated[AuthSession | None, Depends(optional_auth_session)]


async def _csrf_token_sent(request: Request) -> str | None:
    header = request.headers.get(CSRF_HEADER)
    if header:
        return header
    if request.headers.get("content-type", "").startswith(
        ("application/x-www-form-urlencoded", "multipart/form-data")
    ):
        value = (await request.form()).get("csrf_token")
        return value if isinstance(value, str) else None
    return None


async def require_csrf(request: Request, auth: OptionalAuthDep) -> None:
    if request.method in SAFE_METHODS or auth is None:
        return
    sent = await _csrf_token_sent(request)
    if not sent or not same(sent, auth.csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or wrong CSRF token")


CsrfDep = Annotated[None, Depends(require_csrf)]


def any_stage_session(auth: OptionalAuthDep, _: CsrfDep) -> AuthSession:
    if auth is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not logged in")
    return auth


AnyStageDep = Annotated[AuthSession, Depends(any_stage_session)]


def current_user(request: Request, session: SessionDep, auth: AnyStageDep) -> User:
    if auth.stage is not SessionStage.FULL:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "login not complete (second factor)")
    user = session.get(User, auth.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or inactive user")
    if user.must_change_password and not request.url.path.startswith(AUTH_PATHS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "change your password first")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def current_actor(user: CurrentUser) -> Actor:
    return Actor.user(user.id, role=user.role.value)


ActorDep = Annotated[Actor, Depends(current_actor)]


def require_admin(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an admin can do this")
    return user


AdminDep = Annotated[User, Depends(require_admin)]


def require_lawyer(user: CurrentUser) -> User:
    if user.role is not UserRole.LAWYER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only a lawyer can do this")
    return user


LawyerDep = Annotated[User, Depends(require_lawyer)]


class Page:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


PageDep = Annotated[Page, Depends()]


def get_packs(request: Request) -> dict[str, LoadedPack]:
    packs: dict[str, LoadedPack] = request.app.state.packs
    return packs


PacksDep = Annotated[dict[str, LoadedPack], Depends(get_packs)]


def get_ai_provider(request: Request) -> LLMProvider | None:
    """The firm's model, or None when AI is off or its settings are unsafe (see app startup)."""
    provider: LLMProvider | None = getattr(request.app.state, "ai_provider", None)
    return provider


AIProviderDep = Annotated[LLMProvider | None, Depends(get_ai_provider)]
