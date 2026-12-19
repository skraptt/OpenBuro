"""Mount the web interface on the FastAPI app."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from core.config import Settings
from core.errors import ConflictError, ForbiddenError, NotFoundError
from core.web import (
    pages_account,
    pages_admin,
    pages_auth,
    pages_deadlines,
    pages_inbox,
    pages_matters,
)
from core.web.context import LANG_COOKIE, STATIC_VERSION, Redirect, redirect, templates
from core.web.i18n import LANGUAGES, Formatter, negotiate, translate
from core.web.security import security_middleware

STATIC_DIR = Path(__file__).parent / "static"
# Paths served as HTML pages. Everything else is the JSON API.
WEB_PREFIXES = (
    "/inbox",
    "/approvals",
    "/calendar",
    "/office",
    "/account",
    "/admin",
    "/login",
    "/setup",
    "/2fa",
    "/enrol",
    "/password",
    "/logout",
    "/language",
)
ERROR_KEYS = {
    NotFoundError: "error.not_found",
    ConflictError: "error.conflict",
    ForbiddenError: "error.forbidden",
}


def is_web(request: Request) -> bool:
    path = request.url.path
    return path == "/" or path.startswith(WEB_PREFIXES)


def error_page(request: Request, settings: Settings, exc: Exception, status_code: int) -> Response:
    """A plain error page in the visitor's language (no session lookup: it may be the error)."""
    cookie = request.cookies.get(LANG_COOKIE)
    lang = (
        cookie
        if cookie in LANGUAGES
        else negotiate(request.headers.get("accept-language"), settings.default_language)
    )
    key = next((k for cls, k in ERROR_KEYS.items() if isinstance(exc, cls)), "error.invalid")
    context = {
        "_": lambda k, **v: translate(lang, k, **v),
        "fmt": Formatter(lang, settings.timezone),
        "lang": lang,
        "languages": LANGUAGES,
        "user": None,
        "csrf_token": "",
        "static_version": STATIC_VERSION,
        "message": key,
    }
    return templates.TemplateResponse(request, "error.html", context, status_code=status_code)


def install(app: FastAPI) -> None:
    app.middleware("http")(security_middleware)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(pages_auth.router)
    app.include_router(pages_inbox.router)
    app.include_router(pages_deadlines.router)
    app.include_router(pages_matters.router)
    app.include_router(pages_admin.router)
    app.include_router(pages_account.router)

    @app.exception_handler(Redirect)
    async def _redirect(request: Request, exc: Redirect) -> Response:
        return redirect(request, exc.url)
