"""The firm's MCP server: tokens, the /mcp endpoint, redaction, proposals, audit.

The end-to-end test runs the app in a separate process (as behind the proxy) and
talks to it with the official MCP client, exactly like Claude Desktop would.
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.apitokens import service as tokens
from core.apitokens.models import ApiToken, TokenScope
from core.audit.models import ActorKind, AuditEvent
from core.config import REPO_ROOT
from core.inbound.models import Channel, InboundItem, InboundStatus
from core.matters.models import Matter
from core.proposals import ProposalStatus
from core.tasks.models import Task
from core.users.models import User, UserRole
from tests.conftest import TEST_SECRET_KEY
from tests.fixtures.generate import SYNTHETIC_TCKN
from tests.pipeline_helpers import add_client, add_matter

SCHEMA = "mcp_e2e"


# --- Tokens ------------------------------------------------------------------------------


def test_token_lifecycle(db: Session, lawyer: User, admin: User, staff: User) -> None:
    new = tokens.create_token(db, lawyer, "Laptop", {TokenScope.PROPOSE}, 30, 365)
    assert new.plaintext.startswith("obk_") and new.token.prefix == new.plaintext[:10]
    assert new.plaintext not in str(db.get(ApiToken, new.token.id).__dict__)  # only the hash
    assert new.token.scopes == ["propose", "read"]
    auth = tokens.authenticate(db, f"Bearer {new.plaintext}")
    assert auth is not None and auth.user.id == lawyer.id and auth.can(TokenScope.PROPOSE)
    assert tokens.authenticate(db, f"Bearer {new.plaintext}x") is None
    assert tokens.authenticate(db, new.plaintext) is None  # no scheme
    with pytest.raises(Exception, match="1 to 365 days"):
        tokens.create_token(db, lawyer, "x", set(), 400, 365)

    # Only the owner or an admin revokes; then it stops working.
    with pytest.raises(Exception, match="owner or an admin"):
        tokens.revoke_token(db, staff, new.token.id)
    tokens.revoke_token(db, admin, new.token.id)
    assert tokens.authenticate(db, f"Bearer {new.plaintext}") is None

    expired = tokens.create_token(db, lawyer, "Old", set(), 1, 365)
    expired.token.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert tokens.authenticate(db, f"Bearer {expired.plaintext}") is None

    active = tokens.create_token(db, lawyer, "Desk", set(), 30, 365)
    lawyer.is_active = False
    db.flush()
    assert tokens.authenticate(db, f"Bearer {active.plaintext}") is None
    actions = set(
        db.scalars(select(AuditEvent.action).where(AuditEvent.entity_type == "api_token"))
    )
    assert actions == {"api_token.create", "api_token.revoke"}


def test_tokens_page(api: TestClient, db: Session, as_lawyer: dict[str, str]) -> None:
    page = api.get("/account/tokens", headers=as_lawyer).text
    assert "Büro MCP sunucusunu açmadı" in page and 'action="/account/tokens"' not in page
    form = {"csrf_token": as_lawyer["X-CSRF-Token"], "name": "Laptop"}
    assert api.post("/account/tokens", data=form, headers=as_lawyer).status_code == 409

    api.app.state.settings.mcp_enabled = True  # type: ignore[attr-defined]
    try:
        resp = api.post("/account/tokens", data=form | {"propose": "true"}, headers=as_lawyer)
        assert resp.status_code == 200
        shown = resp.text.split('<code id="new-token" class="secret">')[1].split("<")[0]
        assert shown.startswith("obk_") and f"Bearer {shown}" in resp.text
        assert resp.headers["cache-control"] == "no-store"
        # Not shown again.
        assert shown not in api.get("/account/tokens", headers=as_lawyer).text
        token = db.scalars(select(ApiToken)).one()
        resp = api.post(
            f"/account/tokens/{token.id}/revoke",
            data={"csrf_token": as_lawyer["X-CSRF-Token"]},
            headers=as_lawyer,
            follow_redirects=False,
        )
        assert resp.headers["location"] == "/account/tokens?done=token_revoked"
        db.refresh(token)
        assert token.revoked_at is not None
    finally:
        api.app.state.settings.mcp_enabled = False  # type: ignore[attr-defined]


def test_mcp_endpoint_is_off_by_default(api: TestClient, as_admin: dict[str, str]) -> None:
    assert api.post("/mcp", json={}).status_code == 404
    assert "OPENBURO_MCP_ENABLED=true" in api.get("/admin/system", headers=as_admin).text


# --- End to end ----------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def mcp_app(database_url: str, tmp_path: Any) -> Iterator[tuple[str, str]]:
    admin = create_engine(database_url)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    url = make_url(database_url).update_query_dict({"options": f"-csearch_path={SCHEMA}"})
    url_text = url.render_as_string(hide_password=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENBURO_")} | {
        "OPENBURO_DATABASE_URL": url_text,
        "OPENBURO_SECRET_KEY": TEST_SECRET_KEY,
        "OPENBURO_STORAGE_DIR": str(tmp_path / "files"),
        "OPENBURO_MCP_ENABLED": "true",
    }
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert migrate.returncode == 0, migrate.stderr
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "core.api.app:app", "--port", str(port)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.2)
        yield f"http://127.0.0.1:{port}", url_text
    finally:
        proc.terminate()
        proc.communicate(timeout=10)
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        admin.dispose()


async def _session(
    base: str, token: str | None, calls: list[tuple[str, dict[str, Any]]]
) -> list[Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    results: list[Any] = []
    async with (
        httpx2.AsyncClient(headers=headers, timeout=30) as http,
        Client(streamable_http_client(f"{base}/mcp", http_client=http)) as client,
    ):
        results.append(sorted(t.name for t in (await client.list_tools()).tools))
        for name, args in calls:
            results.append(await client.call_tool(name, args))
    return results


def _json(result: Any) -> Any:
    assert not result.is_error, result.content
    if result.structured_content is not None:
        data = result.structured_content
        return data.get("result", data) if isinstance(data, dict) else data
    return json.loads(result.content[0].text)


def test_end_to_end(mcp_app: tuple[str, str]) -> None:
    base, url = mcp_app
    engine = create_engine(url)
    with Session(engine) as db:
        lawyer = User(name="Avukat", email="a@example.test", role=UserRole.LAWYER, is_active=True)
        db.add(lawyer)
        db.flush()
        client = add_client(db, name="Zeynep Örnekoğlu")
        matter = add_matter(db, client, file_numbers={"esas": "2026/123"}, title="Kira alacağı")
        item = InboundItem(
            channel=Channel.MANUAL,
            subject="Tebligat",
            status=InboundStatus.LINKED,
            body_text=f"Zeynep Örnekoğlu, TCKN {SYNTHETIC_TCKN}, gerekçeli karar tebliğ edildi.",
            received_at=datetime(2026, 12, 1, tzinfo=UTC),
            attachments=[],
            references=[],
            extracted={},
            matter_id=matter.id,
        )
        db.add(item)
        db.commit()
        reader = tokens.create_token(db, lawyer, "Okuyucu", set(), 30, 365).plaintext
        writer = tokens.create_token(db, lawyer, "Claude", {TokenScope.PROPOSE}, 30, 365).plaintext
        matter_id, item_id, lawyer_id = str(matter.id), str(item.id), lawyer.id

    # Without a token: refused before the MCP layer.
    raw = httpx2.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert raw.status_code == 401 and raw.headers["www-authenticate"].startswith("Bearer")

    tools, found, opened, read_item, refused = asyncio.run(
        _session(
            base,
            reader,
            [
                ("search_matters", {"query": "2026/123"}),
                ("get_matter", {"matter_id": matter_id}),
                ("get_item", {"item_id": item_id}),
                ("propose_task", {"title": "x"}),
            ],
        )
    )
    assert tools == [
        "get_item",
        "get_matter",
        "list_inbox",
        "propose_deadline",
        "propose_task",
        "search_matters",
        "upcoming_deadlines",
    ]
    [row] = _json(found)
    assert row["id"] == matter_id and row["client"] == "[NAME_1]"  # redacted
    assert _json(opened)["recent_items"][0]["id"] == item_id
    text_out = _json(read_item)["text"]
    assert "Zeynep" not in text_out and SYNTHETIC_TCKN not in text_out
    assert "[NAME_1]" in text_out and "[TCKN_1]" in text_out
    assert refused.is_error and "propose" in refused.content[0].text  # read-only token

    _, task_result, deadline_result = asyncio.run(
        _session(
            base,
            writer,
            [
                # The placeholder is restored on the way in (same token, same mapping).
                ("get_item", {"item_id": item_id}),
                ("propose_task", {"title": "[NAME_1] ile görüş", "matter_id": matter_id}),
                (
                    "propose_deadline",
                    {
                        "pack_id": "tr",
                        "rule_id": "hmk.istinaf",
                        "trigger_date": "2026-07-10",
                        "matter_id": matter_id,
                    },
                ),
            ],
        )
    )[1:]
    task_out = _json(task_result)
    deadline_out = _json(deadline_result)
    assert task_out["status"] == "proposed"
    assert deadline_out["status"] == "proposed" and deadline_out["due_date"] == "2026-09-07"
    assert deadline_out["steps"]

    with Session(engine) as db:
        task = db.get(Task, task_out["id"])
        assert task is not None and task.title == "Zeynep Örnekoğlu ile görüş"
        assert task.status is ProposalStatus.PROPOSED and task.origin is ActorKind.AI
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action.like("mcp.%"))))
        assert {e.action for e in events} >= {
            "mcp.search_matters",
            "mcp.get_matter",
            "mcp.get_item",
            "mcp.propose_task",
            "mcp.propose_deadline",
        }
        assert all(e.actor_kind is ActorKind.AI and e.actor_user_id == lawyer_id for e in events)
        assert all("Zeynep" not in str(e.detail) for e in events)
        # Revoked: refused at once.
        token = db.scalars(select(ApiToken).where(ApiToken.name == "Claude")).one()
        token.revoked_at = datetime.now(UTC)
        db.commit()
        assert db.scalars(select(Matter)).one().title == "Kira alacağı"
    engine.dispose()
    raw = httpx2.post(
        f"{base}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Authorization": f"Bearer {writer}"},
    )
    assert raw.status_code == 401
