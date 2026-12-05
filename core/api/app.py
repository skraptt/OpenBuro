from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from core.api.routers import deadlines, inbound, matters, system, tasks, users
from core.config import Settings, get_settings
from core.errors import ConflictError, DomainError, ForbiddenError, NotFoundError
from core.packs.loader import discover

_STATUS = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
    ForbiddenError: status.HTTP_403_FORBIDDEN,
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # A broken pack stops startup: better than silently missing deadline rules.
        app.state.packs = discover(settings.packs_dir, settings.enabled_pack_ids())
        yield

    app = FastAPI(title="OpenBüro", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        code = _STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST)
        return JSONResponse(status_code=code, content={"detail": str(exc)})

    for router in (
        system.router,
        users.router,
        matters.clients,
        matters.matters,
        inbound.router,
        tasks.router,
        deadlines.router,
    ):
        app.include_router(router)
    return app


app = create_app()
