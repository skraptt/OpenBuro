"""Questions about a matter: the tool loop, knowledge servers over MCP, privacy, audit."""

import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.ai.anthropic_provider import _echoable, _to_anthropic
from core.ai.base import ChatMessage, ChatTurn, ToolCall, ToolResult, ToolSpec
from core.ai.fake import FakeProvider
from core.ai.openai_provider import _to_openai
from core.assistant import questions
from core.assistant.ask import MAX_ROUNDS
from core.assistant.models import MatterQuestion
from core.audit.models import ActorKind, AuditEvent
from core.audit.service import Actor
from core.errors import AIUnavailableError
from core.matters.models import Matter
from core.packs.loader import LoadedPack
from core.users.models import User
from packs.tr.pack import MEVZUAT_URL_ENV
from tests.pipeline_helpers import add_client, add_matter

SEARCH = "tr-mevzuat__search_legislation"


def legislation_server(received: list[dict[str, object]]) -> MCPServer:
    """A stand-in for Türk Mevzuat MCP (synthetic article text)."""
    server = MCPServer(name="fake-mevzuat")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_legislation(query: str) -> str:
        received.append({"query": query})
        return (
            "HMK m. 345: İstinaf yoluna başvuru süresi iki haftadır. "
            "https://www.mevzuat.gov.tr/mevzuat?MevzuatNo=6100"
        )

    @server.tool(annotations=ToolAnnotations(destructive_hint=True))
    def delete_everything() -> str:  # must never be offered to the model
        return "deleted"

    return server


def turn(text: str = "", calls: list[ToolCall] | None = None) -> ChatTurn:
    return ChatTurn(text=text, tool_calls=calls or [], provider="fake", model="fake-ask-1", raw={})


def scripted(*turns: ChatTurn) -> FakeProvider:
    queue = list(turns)

    def respond(system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatTurn:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return FakeProvider(respond=lambda *a: None, chat_respond=respond)  # type: ignore[arg-type]


@pytest.fixture
def mevzuat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MEVZUAT_URL_ENV, "https://mevzuat.invalid/mcp")


def _matter(db: Session) -> Matter:
    client = add_client(db, name="Zeynep Örnekoğlu")
    return add_matter(db, client, file_numbers={"esas": "2026/123"}, title="Kira alacağı")


def test_question_with_legislation_lookup(
    db: Session, packs: dict[str, LoadedPack], lawyer: User, mevzuat: None
) -> None:
    matter = _matter(db)
    received: list[dict[str, object]] = []
    provider = scripted(
        turn(calls=[ToolCall("c1", SEARCH, {"query": "[NAME_1] istinaf süresi"})]),
        turn("[NAME_1] için istinaf süresi iki haftadır (HMK m. 345)."),
    )
    entry = questions.ask(
        db,
        provider,
        packs,
        matter.id,
        "Zeynep Örnekoğlu için istinaf süresi ne kadar?",
        Actor.user(lawyer.id, role="lawyer"),
        language="tr",
        redact=True,
        knowledge_targets={"tr-mevzuat": legislation_server(received)},
    )
    # The knowledge server got placeholders, never the client's name.
    assert received == [{"query": "[NAME_1] istinaf süresi"}]
    # The model saw only read-only tools, prefixed with the server name.
    system, first_messages, tools = provider.chat_calls[0]
    assert [t.name for t in tools] == [SEARCH]
    assert "Zeynep" not in first_messages[0].text and "[NAME_1]" in first_messages[0].text
    assert "Write in Turkish" in system and "tools to search and read legislation" in system
    # The tool result went back as data, after the assistant turn.
    _, second_messages, _ = provider.chat_calls[1]
    assert [m.role for m in second_messages] == ["user", "assistant", "tool_results"]
    assert "<tool_result>" in second_messages[2].results[0].content
    # Stored: name restored in the answer; the redacted search terms are kept.
    assert entry.answer == "Zeynep Örnekoğlu için istinaf süresi iki haftadır (HMK m. 345)."
    assert entry.consulted == [
        {
            "server": "tr-mevzuat",
            "tool": "search_legislation",
            "arguments": {"query": "[NAME_1] istinaf süresi"},
            "error": False,
        }
    ]
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "ai.matter_question")).one()
    assert event.actor_kind is ActorKind.AI and event.actor_user_id == lawyer.id
    assert event.detail["tool_calls"] == {"tr-mevzuat/search_legislation": 1}
    assert event.detail["model_turns"] == 2
    assert "Zeynep" not in str(event.detail) and "istinaf" not in str(event.detail)


def test_without_knowledge_server(
    db: Session, packs: dict[str, LoadedPack], lawyer: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MEVZUAT_URL_ENV, raising=False)
    matter = _matter(db)
    provider = scripted(turn("Kanun metnine bakamıyorum."))
    entry = questions.ask(
        db,
        provider,
        packs,
        matter.id,
        "Süre nedir?",
        Actor.user(lawyer.id),
        language="en",
        redact=True,
    )
    system, _, tools = provider.chat_calls[0]
    assert tools == [] and "no legislation tools" in system
    assert entry.consulted == []


def test_unknown_tool_and_round_limit(
    db: Session, packs: dict[str, LoadedPack], lawyer: User, mevzuat: None
) -> None:
    matter = _matter(db)
    # The model never stops calling tools: the loop ends after MAX_ROUNDS + 1 turns.
    looping = turn("ara cevap", [ToolCall("x", "not_a_tool", {})])
    provider = scripted(looping)
    entry = questions.ask(
        db,
        provider,
        packs,
        matter.id,
        "?",
        Actor.user(lawyer.id),
        language="tr",
        redact=True,
        knowledge_targets={"tr-mevzuat": legislation_server([])},
    )
    assert len(provider.chat_calls) == MAX_ROUNDS + 1
    last_messages = provider.chat_calls[-1][1]
    assert "used all tool calls" in last_messages[-1].text
    assert last_messages[2].results[0].is_error  # unknown tool → error result
    assert entry.answer == "ara cevap"


def test_unreachable_knowledge_server(
    db: Session, packs: dict[str, LoadedPack], lawyer: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEVZUAT_URL_ENV, "http://127.0.0.1:9/mcp")  # nothing listens there
    matter = _matter(db)
    with pytest.raises(AIUnavailableError) as exc:
        questions.ask(
            db,
            scripted(turn("x")),
            packs,
            matter.id,
            "?",
            Actor.user(lawyer.id),
            language="tr",
            redact=True,
        )
    assert exc.value.reason == "knowledge"
    failed = db.scalars(
        select(AuditEvent).where(AuditEvent.action == "ai.matter_question.failed")
    ).one()
    assert failed.detail["knowledge_servers"] == ["tr-mevzuat"]
    assert db.scalars(select(MatterQuestion)).first() is None


def test_pack_reads_the_token_but_never_shows_it(
    packs: dict[str, LoadedPack], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEVZUAT_URL_ENV, "https://mevzuat.example/mcp")
    monkeypatch.setenv("OPENBURO_TR_MEVZUAT_MCP_TOKEN", "s3cret")
    [config] = packs["tr"].pack.knowledge_servers()
    assert config.headers == {"Authorization": "Bearer s3cret"}
    assert "s3cret" not in repr(config)


# --- Provider message translation ------------------------------------------------------


def test_anthropic_echo_and_results() -> None:
    blocks = [
        SimpleNamespace(type="thinking"),
        SimpleNamespace(type="tool_use"),
        SimpleNamespace(type="text"),
        SimpleNamespace(type="fallback"),
        SimpleNamespace(type="thinking"),
        SimpleNamespace(type="tool_use"),
    ]
    # Before the fallback: only text survives; the fallback block and after: unchanged.
    assert [b.type for b in _echoable(blocks)] == [
        "text",
        "fallback",
        "thinking",
        "tool_use",
    ]
    plain = [SimpleNamespace(type="thinking"), SimpleNamespace(type="tool_use")]
    assert _echoable(plain) == plain
    message = _to_anthropic(
        ChatMessage.tool_results([ToolResult("t1", "ok"), ToolResult("t2", "bad", True)])
    )
    assert message["role"] == "user"
    content: list[dict[str, object]] = list(message["content"])  # type: ignore[arg-type]
    assert [r["tool_use_id"] for r in content] == ["t1", "t2"]


def test_openai_messages() -> None:
    raw = {"role": "assistant", "content": None, "tool_calls": [{"id": "a"}]}
    assert _to_openai(
        ChatMessage.assistant(
            turn().__class__(text="", tool_calls=[], provider="openai", model="m", raw=raw)
        )
    ) == [raw]
    assert _to_openai(ChatMessage.tool_results([ToolResult("a", "x")])) == [
        {"role": "tool", "tool_call_id": "a", "content": "x"}
    ]


# --- API and web -----------------------------------------------------------------------


def test_api_and_web(
    api: TestClient, db: Session, as_lawyer: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MEVZUAT_URL_ENV, raising=False)
    matter = _matter(db)
    url = f"/matters/{matter.id}/questions"
    assert api.post(url, json={"question": "?"}, headers=as_lawyer).status_code == 503
    api.app.state.ai_provider = scripted(turn("Cevap <b>metni</b>"))  # type: ignore[attr-defined]
    created = api.post(url, json={"question": "Ne durumda?"}, headers=as_lawyer)
    assert created.status_code == 201, created.text
    assert api.get(url, headers=as_lawyer).json()[0]["answer"] == "Cevap <b>metni</b>"

    page_url = f"/office/matters/{matter.id}"
    page = api.get(page_url, headers=as_lawyer).text
    assert "Cevap &lt;b&gt;metni&lt;/b&gt;" in page  # escaped
    assert "Mevzuat kaynağı bağlı değil" in page
    form = {"csrf_token": as_lawyer["X-CSRF-Token"], "question": "Başka?"}
    resp = api.post(f"{page_url}/questions", data=form, headers=as_lawyer, follow_redirects=False)
    assert resp.headers["location"] == f"{page_url}?done=answered#questions"
    monkeypatch.setenv(MEVZUAT_URL_ENV, "https://mevzuat.example/mcp")
    assert "Mevzuat kaynağı: Türk Mevzuat" in api.get(page_url, headers=as_lawyer).text


ARTICLE = {"law": "HMK", "article": "345"}
FAKE_SERVER = """
import sys
from mcp.server.mcpserver import MCPServer
server = MCPServer(name="fake-mevzuat")

@server.tool()
def get_article(law: str, article: str) -> str:
    return f"{law} m. {article}: (sentetik madde metni)"

server.run("streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
"""


def test_real_http_transport(
    db: Session, packs: dict[str, LoadedPack], lawyer: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The knowledge server over Streamable HTTP in another process, as in production."""

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "-c", FAKE_SERVER, str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                break
            except OSError:
                time.sleep(0.1)
        monkeypatch.setenv(MEVZUAT_URL_ENV, f"http://127.0.0.1:{port}/mcp")
        monkeypatch.setenv("OPENBURO_TR_MEVZUAT_MCP_TOKEN", "test-token")
        provider = scripted(
            turn(
                calls=[ToolCall("c1", "tr-mevzuat__get_article", {"law": "HMK", "article": "345"})]
            ),
            turn("Bkz. HMK m. 345."),
        )
        entry = questions.ask(
            db,
            provider,
            packs,
            _matter(db).id,
            "Hangi madde?",
            Actor.user(lawyer.id),
            language="tr",
            redact=True,
        )
        result = provider.chat_calls[1][1][2].results[0]
        assert "HMK m. 345: (sentetik madde metni)" in result.content and not result.is_error
        assert entry.answer == "Bkz. HMK m. 345."
    finally:
        proc.terminate()
        proc.wait(timeout=10)
