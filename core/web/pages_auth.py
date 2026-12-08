"""Login pages: first-run setup, password, second factor, enrolment, password change."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from core.api.deps import SESSION_COOKIE, CsrfDep
from core.api.routers.auth import _client_ip, _set_cookie
from core.auth import service
from core.auth.models import SessionStage
from core.auth.service import AuthError, LockedError, PasswordPolicyError
from core.errors import ConflictError
from core.users.models import UserRole
from core.web.context import LANG_COOKIE, AnyPage, Page, Redirect, redirect
from core.web.i18n import LANGUAGES

router = APIRouter(include_in_schema=False)

Text = Annotated[str, Form(max_length=1000)]


def _login_limited(request: Request) -> bool:
    return not request.app.state.login_limiter.allow(_client_ip(request))


def _error_key(exc: Exception) -> str:
    if isinstance(exc, LockedError):
        return "auth.error.locked"
    if isinstance(exc, PasswordPolicyError):
        return "auth.error.weak_password"
    return "auth.error.generic"


# --- First run ------------------------------------------------------------------------------


@router.get("/setup")
def setup_page(page: AnyPage) -> Response:
    if not service.needs_setup(page.session):
        raise Redirect("/login")
    return page.render("auth/setup.html")


@router.post("/setup")
def setup(
    page: AnyPage,
    name: Annotated[str, Form(min_length=1, max_length=200)],
    email: Annotated[str, Form(min_length=3, max_length=320)],
    password: Text,
    role: Annotated[UserRole, Form()] = UserRole.LAWYER,
) -> Response:
    if not service.needs_setup(page.session):
        raise Redirect("/login")
    if _login_limited(page.request):
        return page.render("auth/setup.html", 429, error="auth.error.rate_limited")
    try:
        new = service.setup(
            page.session,
            page.settings,
            name=name,
            email=email,
            password=password,
            role=role,
            ip=_client_ip(page.request),
            user_agent=page.request.headers.get("user-agent"),
        )
    except (PasswordPolicyError, ConflictError) as exc:
        return page.render("auth/setup.html", 422, error=_error_key(exc), name=name, email=email)
    response = redirect(page.request, "/enrol")
    _set_cookie(response, page.settings, new)
    return response


# --- Password -------------------------------------------------------------------------------


@router.get("/login")
def login_page(page: AnyPage) -> Response:
    if service.needs_setup(page.session):
        raise Redirect("/setup")
    if page.auth and page.auth.stage is SessionStage.FULL:
        raise Redirect("/inbox")
    return page.render("auth/login.html")


@router.post("/login")
def login(page: AnyPage, email: Text, password: Text) -> Response:
    if _login_limited(page.request):
        return page.render("auth/login.html", 429, error="auth.error.rate_limited", email=email)
    try:
        new = service.login(
            page.session,
            page.settings,
            email=email,
            password=password,
            ip=_client_ip(page.request),
            user_agent=page.request.headers.get("user-agent"),
        )
    except AuthError as exc:
        return page.render("auth/login.html", 401, error=_error_key(exc), email=email)
    next_url = "/2fa" if new.session.stage is SessionStage.PASSWORD else "/enrol"
    response = redirect(page.request, next_url)
    _set_cookie(response, page.settings, new)
    return response


@router.post("/logout")
def logout(page: AnyPage, _: CsrfDep) -> Response:
    if page.auth is not None:
        service.logout(page.session, page.auth)
    response = redirect(page.request, "/login")
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- Second factor --------------------------------------------------------------------------


def _pending(page: AnyPage, stage: SessionStage) -> None:
    if page.auth is None or page.user is None:
        raise Redirect("/login")
    if page.auth.stage is SessionStage.FULL:
        raise Redirect("/inbox")
    if page.auth.stage is not stage:
        raise Redirect("/2fa" if page.auth.stage is SessionStage.PASSWORD else "/enrol")


@router.get("/2fa")
def two_factor_page(page: AnyPage) -> Response:
    _pending(page, SessionStage.PASSWORD)
    return page.render("auth/two_factor.html")


@router.post("/2fa")
def two_factor(
    page: AnyPage,
    _: CsrfDep,
    code: Annotated[str, Form(max_length=64)],
    method: Annotated[str, Form()] = "totp",
) -> Response:
    _pending(page, SessionStage.PASSWORD)
    assert page.auth is not None and page.user is not None
    if _login_limited(page.request):
        return page.render("auth/two_factor.html", 429, error="auth.error.rate_limited")
    check = service.use_recovery_code if method == "recovery" else service.verify_totp
    try:
        check(page.session, page.settings, page.auth, page.user, code)
    except AuthError as exc:
        key = "auth.error.wrong_code" if not isinstance(exc, LockedError) else _error_key(exc)
        return page.render("auth/two_factor.html", 401, error=key, method=method)
    return redirect(page.request, "/inbox")


@router.get("/enrol")
def enrol_page(page: AnyPage) -> Response:
    _pending(page, SessionStage.ENROL)
    assert page.auth is not None and page.user is not None
    enrolment = service.current_enrolment(page.session, page.settings, page.auth, page.user)
    return page.render("auth/enrol.html", enrolment=enrolment)


@router.post("/enrol")
def enrol(page: AnyPage, _: CsrfDep, code: Annotated[str, Form(max_length=64)]) -> Response:
    _pending(page, SessionStage.ENROL)
    assert page.auth is not None and page.user is not None
    try:
        codes = service.confirm_enrolment(page.session, page.settings, page.auth, page.user, code)
    except AuthError as exc:
        enrolment = service.current_enrolment(page.session, page.settings, page.auth, page.user)
        key = "auth.error.wrong_code" if not isinstance(exc, LockedError) else _error_key(exc)
        return page.render("auth/enrol.html", 401, enrolment=enrolment, error=key)
    # Shown once, on this response only: nothing stores them in clear.
    return page.render("auth/recovery_codes.html", codes=codes)


# --- Password change ------------------------------------------------------------------------


@router.get("/password")
def password_page(page: Page) -> Response:
    return page.render("auth/password.html")


@router.post("/password")
def change_password(page: Page, _: CsrfDep, current: Text, new: Text) -> Response:
    assert page.auth is not None and page.user is not None
    try:
        service.change_password(page.session, page.auth, page.user, current, new)
    except (AuthError, PasswordPolicyError) as exc:
        key = (
            "auth.error.weak_password"
            if isinstance(exc, PasswordPolicyError)
            else ("auth.error.wrong_password")
        )
        return page.render("auth/password.html", 422, error=key)
    return redirect(page.request, "/inbox")


# --- Language -------------------------------------------------------------------------------


@router.post("/language")
def set_language(
    page: AnyPage, _: CsrfDep, lang: Annotated[str, Form()], back: Annotated[str, Form()] = "/"
) -> Response:
    if lang not in LANGUAGES:
        lang = page.settings.default_language
    if page.user is not None and page.auth is not None and page.auth.stage is SessionStage.FULL:
        page.user.language = lang
        page.session.commit()
    # Only same-site paths: never redirect to another host.
    target = back if back.startswith("/") and not back.startswith("//") else "/"
    response = redirect(page.request, target)
    response.set_cookie(
        LANG_COOKIE,
        lang,
        max_age=365 * 24 * 3600,
        samesite="strict",
        secure=page.settings.cookie_secure,
    )
    return response
