"""The user's own account: personal access tokens for the firm's MCP server."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form
from fastapi.responses import Response

from core.api.deps import CsrfDep
from core.apitokens import service
from core.apitokens.models import TokenScope
from core.errors import ConflictError
from core.web.context import Page, PageContext, redirect

router = APIRouter(include_in_schema=False)
DAY_CHOICES = (30, 90, 365)


def _render(
    page: PageContext,
    *,
    new_token: str | None = None,
    error: tuple[str, dict[str, str]] | None = None,
    done: str | None = None,
    status_code: int = 200,
) -> Response:
    assert page.user is not None
    base = str(page.request.base_url).rstrip("/")
    return page.render(
        "account/tokens.html",
        status_code=status_code,
        tokens=service.list_tokens(page.session, page.user.id),
        enabled=page.settings.mcp_enabled,
        redacted=page.settings.mcp_redact,
        new_token=new_token,
        mcp_url=f"{base}/mcp",
        day_choices=[d for d in DAY_CHOICES if d <= page.settings.mcp_token_max_days],
        error=error,
        done=done,
    )


@router.get("/account/tokens")
def tokens(page: Page, done: str | None = None) -> Response:
    return _render(page, done=done if done == "token_revoked" else None)


@router.post("/account/tokens")
def create_token(
    page: Page,
    _: CsrfDep,
    name: Annotated[str, Form(max_length=100)] = "",
    propose: Annotated[bool, Form()] = False,
    days: Annotated[int, Form()] = 90,
) -> Response:
    assert page.user is not None
    if not page.settings.mcp_enabled:
        return _render(page, error=("tokens.error.disabled", {}), status_code=409)
    scopes = {TokenScope.READ, *([TokenScope.PROPOSE] if propose else [])}
    try:
        new = service.create_token(
            page.session, page.user, name, scopes, days, page.settings.mcp_token_max_days
        )
    except ConflictError:
        return _render(page, error=("tokens.error.form", {}), status_code=422)
    # Shown once, on this response only: it is not stored and not in any URL.
    return _render(page, new_token=new.plaintext)


@router.post("/account/tokens/{token_id}/revoke")
def revoke_token(page: Page, _: CsrfDep, token_id: uuid.UUID) -> Response:
    assert page.user is not None
    service.revoke_token(page.session, page.user, token_id)
    return redirect(page.request, "/account/tokens?done=token_revoked")
