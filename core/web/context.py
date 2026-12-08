"""Request context for HTML pages: who is logged in, which language, rendering."""

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.api.deps import SESSION_COOKIE, SessionDep, SettingsDep
from core.auth import service as auth_service
from core.auth.models import AuthSession, SessionStage
from core.config import Settings
from core.deadlines.models import Deadline
from core.proposals import ProposalStatus
from core.tasks.models import Task
from core.users.models import User
from core.web.i18n import LANGUAGES, Formatter, negotiate, translate

TEMPLATES_DIR = Path(__file__).parent / "templates"
LANG_COOKIE = "openburo_lang"
STATIC_VERSION = "6"  # bump to make browsers reload app.css / app.js

templates = Jinja2Templates(directory=TEMPLATES_DIR)


class Redirect(Exception):
    """Leave the current page for ``url`` (login step, setup, ...)."""

    def __init__(self, url: str) -> None:
        self.url = url


def redirect(request: Request, url: str) -> Response:
    """A full-page redirect, also from inside an HTMX request."""
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


@dataclass
class PageContext:
    request: Request
    session: Session
    settings: Settings
    lang: str
    auth: AuthSession | None
    user: User | None

    @property
    def fmt(self) -> Formatter:
        return Formatter(self.lang, self.settings.timezone)

    def t(self, key: str, **values: object) -> str:
        return translate(self.lang, key, **values)

    def pending_count(self) -> int:
        """Proposals waiting for a decision (shown in the menu)."""
        if self.user is None:
            return 0
        return sum(
            self.session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.status == ProposalStatus.PROPOSED)
            )
            or 0
            for model in (Deadline, Task)
        )

    def render(self, template: str, status_code: int = 200, **values: Any) -> HTMLResponse:
        context = {
            "pending_count": self.pending_count,
            "_": self.t,
            "fmt": self.fmt,
            "lang": self.lang,
            "languages": LANGUAGES,
            "user": self.user,
            "csrf_token": self.auth.csrf_token if self.auth else "",
            "static_version": STATIC_VERSION,
            **values,
        }
        return templates.TemplateResponse(self.request, template, context, status_code=status_code)


def _language(request: Request, settings: Settings, user: User | None) -> str:
    if user is not None and user.language in LANGUAGES:
        return user.language
    cookie = request.cookies.get(LANG_COOKIE)
    if cookie in LANGUAGES:
        return cookie
    return negotiate(request.headers.get("accept-language"), settings.default_language)


def page_context(request: Request, session: SessionDep, settings: SettingsDep) -> PageContext:
    """Anyone, logged in or not (login and setup pages)."""
    auth = auth_service.resolve(session, settings, request.cookies.get(SESSION_COOKIE))
    user = session.get(User, auth.user_id) if auth else None
    if user is not None and not user.is_active:
        auth, user = None, None
    return PageContext(request, session, settings, _language(request, settings, user), auth, user)


AnyPage = Annotated[PageContext, Depends(page_context)]


def logged_in_page(page: AnyPage) -> PageContext:
    """A fully logged-in user; otherwise redirect to the next login step."""
    if page.auth is None or page.user is None:
        raise Redirect("/setup" if auth_service.needs_setup(page.session) else "/login")
    if page.auth.stage is SessionStage.PASSWORD:
        raise Redirect("/2fa")
    if page.auth.stage is SessionStage.ENROL:
        raise Redirect("/enrol")
    if page.user.must_change_password and page.request.url.path != "/password":
        raise Redirect("/password")
    return page


Page = Annotated[PageContext, Depends(logged_in_page)]
