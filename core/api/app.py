import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.routing import Route

from core.ai.base import AIConfigError
from core.ai.factory import build_provider
from core.api.deps import current_user
from core.api.routers import auth, deadlines, inbound, matters, system, tasks, users
from core.auth.crypto import SecretBox
from core.auth.ratelimit import SlidingWindowLimiter
from core.auth.service import AuthError, LockedError, PasswordPolicyError
from core.config import Settings, get_settings
from core.db import get_session
from core.errors import (
    AIUnavailableError,
    ConflictError,
    DomainError,
    ForbiddenError,
    NotFoundError,
    UnsupportedMediaError,
)
from core.firm_mcp.server import FirmMCP, session_opener
from core.packs.loader import discover
from core.storage import FileStorage
from core.web import setup as web

log = logging.getLogger(__name__)

_STATUS = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
    ForbiddenError: status.HTTP_403_FORBIDDEN,
    UnsupportedMediaError: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    AIUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AuthError: status.HTTP_401_UNAUTHORIZED,
    LockedError: status.HTTP_429_TOO_MANY_REQUESTS,
    PasswordPolicyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # A broken pack stops startup: better than silently missing deadline rules.
        app.state.packs = discover(settings.packs_dir, settings.enabled_pack_ids())
        app.state.storage = FileStorage(settings.storage_dir)
        # No login without a secret key: refuse to start rather than store TOTP secrets
        # in a form anyone with the database could read.
        SecretBox(settings.secret_key.get_secret_value())
        # The assistant: None when AI is off. Unsafe settings (an external provider without
        # the firm's opt-in) switch it off rather than stopping the whole office.
        if not hasattr(app.state, "ai_provider"):
            try:
                app.state.ai_provider = build_provider(settings)
            except AIConfigError as exc:
                log.error("AI assistant disabled: %s", exc)
                app.state.ai_provider = None
        if not settings.mcp_enabled:
            yield
            return
        # The firm's data for MCP clients (opt-in): /mcp, personal tokens, proposals only.
        firm = FirmMCP(
            session_opener(lambda: app.dependency_overrides.get(get_session, get_session)()),
            app.state.packs,
            redact=settings.mcp_redact,
        )
        app.router.routes.append(
            Route("/mcp", firm, methods=["GET", "POST", "DELETE"], include_in_schema=False)
        )
        app.state.firm_mcp = firm
        async with firm.lifespan():
            yield

    app = FastAPI(title="OpenBüro", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.login_limiter = SlidingWindowLimiter(settings.login_ip_limit, 600)

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> Response:
        code = _STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST)
        if web.is_web(request):
            return web.error_page(request, settings, exc, code)
        return JSONResponse(status_code=code, content={"detail": str(exc)})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
        if web.is_web(request):
            return web.error_page(request, settings, exc, status.HTTP_422_UNPROCESSABLE_CONTENT)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": jsonable_encoder(exc.errors())},
        )

    # The web interface (HTML pages, static files, security headers).
    web.install(app)
    # Public: health check and the login flow. Everything else needs a full login.
    app.include_router(system.public)
    app.include_router(auth.router)
    logged_in = [Depends(current_user)]
    for router in (
        system.router,
        users.router,
        matters.clients,
        matters.matters,
        inbound.router,
        tasks.router,
        deadlines.router,
    ):
        app.include_router(router, dependencies=logged_in)
    return app


app = create_app()
