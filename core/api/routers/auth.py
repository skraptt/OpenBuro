"""Login endpoints. The UI (M4) uses the same flow; see core/auth/service.py."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from core.api.deps import (
    SESSION_COOKIE,
    AnyStageDep,
    CurrentUser,
    OptionalAuthDep,
    SessionDep,
    SettingsDep,
)
from core.auth import service
from core.auth.models import AuthSession
from core.auth.ratelimit import SlidingWindowLimiter
from core.auth.schemas import (
    AuthState,
    AuthUser,
    CodeRequest,
    EnrolmentStart,
    LoginRequest,
    PasswordChange,
    RecoveryCodes,
    SetupRequest,
)
from core.users.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    # Behind caddy, uvicorn --proxy-headers puts the forwarded client address here
    # (FORWARDED_ALLOW_IPS in docker-compose.yml says whose X-Forwarded-For to trust).
    return request.client.host if request.client else "unknown"


def rate_limited(request: Request) -> None:
    limiter: SlidingWindowLimiter = request.app.state.login_limiter
    if not limiter.allow(_client_ip(request)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many attempts, wait a while")


RateLimited = Annotated[None, Depends(rate_limited)]


def _state(session: SessionDep, auth: AuthSession | None) -> AuthState:
    if auth is None:
        return AuthState(setup_needed=service.needs_setup(session))
    user = session.get(User, auth.user_id)
    assert user is not None
    return AuthState(
        setup_needed=False,
        stage=auth.stage,
        csrf_token=auth.csrf_token,
        user=AuthUser.model_validate(user, from_attributes=True),
    )


def _set_cookie(response: Response, settings: SettingsDep, new: service.NewSession) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        new.token,
        max_age=settings.session_max_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


@router.get("/state", response_model=AuthState)
def state(session: SessionDep, auth: OptionalAuthDep) -> AuthState:
    return _state(session, auth)


@router.post("/setup", response_model=AuthState, status_code=status.HTTP_201_CREATED)
def setup(
    data: SetupRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    _: RateLimited,
) -> AuthState:
    """First run only: create the first user (an admin), then set up two-factor login."""
    new = service.setup(
        session,
        settings,
        name=data.name,
        email=data.email,
        password=data.password,
        role=data.role,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_cookie(response, settings, new)
    return _state(session, new.session)


@router.post("/login", response_model=AuthState)
def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    _: RateLimited,
) -> AuthState:
    new = service.login(
        session,
        settings,
        email=data.email,
        password=data.password,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_cookie(response, settings, new)
    return _state(session, new.session)


def _user(session: SessionDep, auth: AuthSession) -> User:
    user = session.get(User, auth.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or inactive user")
    return user


@router.post("/totp", response_model=AuthState)
def totp(
    data: CodeRequest,
    session: SessionDep,
    settings: SettingsDep,
    auth: AnyStageDep,
    _: RateLimited,
) -> AuthState:
    service.verify_totp(session, settings, auth, _user(session, auth), data.code)
    return _state(session, auth)


@router.post("/recovery", response_model=AuthState)
def recovery(
    data: CodeRequest,
    session: SessionDep,
    settings: SettingsDep,
    auth: AnyStageDep,
    _: RateLimited,
) -> AuthState:
    service.use_recovery_code(session, settings, auth, _user(session, auth), data.code)
    return _state(session, auth)


@router.post("/enrol/start", response_model=EnrolmentStart)
def enrol_start(session: SessionDep, settings: SettingsDep, auth: AnyStageDep) -> EnrolmentStart:
    enrolment = service.start_enrolment(session, settings, auth, _user(session, auth))
    return EnrolmentStart(uri=enrolment.uri, qr_svg=enrolment.qr_svg, secret=enrolment.secret)


@router.post("/enrol/confirm", response_model=RecoveryCodes)
def enrol_confirm(
    data: CodeRequest,
    session: SessionDep,
    settings: SettingsDep,
    auth: AnyStageDep,
    _: RateLimited,
) -> RecoveryCodes:
    codes = service.confirm_enrolment(session, settings, auth, _user(session, auth), data.code)
    return RecoveryCodes(recovery_codes=codes)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    data: PasswordChange, session: SessionDep, auth: AnyStageDep, user: CurrentUser
) -> None:
    service.change_password(session, auth, user, data.current, data.new)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, session: SessionDep, auth: AnyStageDep) -> None:
    service.logout(session, auth)
    response.delete_cookie(SESSION_COOKIE, path="/")
