"""The standalone deadline MCP server: in process and as a real stdio subprocess."""

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from mcp import Client, StdioServerParameters

from core.config import REPO_ROOT, Settings
from core.deadline_mcp.server import NOTICE, create_server
from core.packs.loader import discover


def _run[T](fn: Callable[[Client], Awaitable[T]], server: Any = None) -> T:
    async def go() -> T:
        target = server or create_server(discover(Settings().packs_dir))
        async with Client(target) as client:
            return await fn(client)

    return asyncio.run(go())


def _call(name: str, args: dict[str, Any]) -> Any:
    async def call(client: Client) -> Any:
        return await client.call_tool(name, args)

    return _run(call)


def test_tools_are_listed_and_read_only() -> None:
    async def tools(client: Client) -> Any:
        return (await client.list_tools()).tools

    listed = _run(tools)
    assert {t.name for t in listed} == {
        "list_packs",
        "list_deadline_rules",
        "compute_deadline",
        "list_holidays",
    }
    for tool in listed:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False


def test_list_packs() -> None:
    result = _call("list_packs", {})
    packs = {p["id"]: p for p in result.structured_content["result"]}
    assert packs["tr"]["timezone"] == "Europe/Istanbul"
    assert packs["tr"]["rule_count"] > 0


def test_list_rules_with_query() -> None:
    result = _call("list_deadline_rules", {"pack_id": "tr", "query": "HMK istinaf"})
    ids = [r["id"] for r in result.structured_content["result"]]
    assert ids == ["hmk.istinaf"]
    assert result.structured_content["result"][0]["verified_by_lawyer"] is False


def test_compute_deadline_matches_the_pack_and_carries_the_notice() -> None:
    # Same case as the conformance examples: ends in the court recess, extended to 7 Sep.
    result = _call(
        "compute_deadline",
        {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-07-10"},
    )
    assert not result.is_error
    data = result.structured_content
    assert data["computation"]["due_date"] == "2026-09-07"
    assert data["computation"]["steps"]
    assert data["computation"]["rule_verified"] is False
    assert data["notice"] == NOTICE


def test_court_recess_exempt_changes_the_result() -> None:
    result = _call(
        "compute_deadline",
        {
            "pack_id": "tr",
            "rule_id": "hmk.istinaf",
            "trigger_date": "2026-07-10",
            "court_recess_exempt": True,
        },
    )
    assert result.structured_content["computation"]["due_date"] == "2026-07-24"


def test_unknown_pack_and_rule_are_tool_errors() -> None:
    bad_pack = _call("list_deadline_rules", {"pack_id": "xx"})
    assert bad_pack.is_error and "installed: tr" in bad_pack.content[0].text
    bad_rule = _call(
        "compute_deadline", {"pack_id": "tr", "rule_id": "nope", "trigger_date": "2026-01-05"}
    )
    assert bad_rule.is_error and "list_deadline_rules" in bad_rule.content[0].text


def test_invalid_input_is_rejected() -> None:
    assert _call("list_holidays", {"pack_id": "tr", "year": 3000}).is_error
    assert _call(
        "compute_deadline", {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "soon"}
    ).is_error


def test_list_holidays_includes_the_court_recess() -> None:
    result = _call("list_holidays", {"pack_id": "tr", "year": 2026})
    holidays = result.structured_content["holidays"]
    assert [h["start"] for h in holidays] == sorted(h["start"] for h in holidays)
    recess = [h for h in holidays if h["kind"] == "court_recess"]
    assert recess and recess[0]["start"] == "2026-07-20" and recess[0]["end"] == "2026-08-31"


def test_stdio_subprocess_needs_no_database_or_secret() -> None:
    """What a desktop MCP client does: start the module and talk over stdin/stdout."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENBURO_")} | {
        "OPENBURO_DATABASE_URL": "postgresql+psycopg://nobody@invalid:1/none"
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "core.deadline_mcp"], cwd=str(REPO_ROOT), env=env
    )

    async def call(client: Client) -> Any:
        return await client.call_tool(
            "compute_deadline",
            {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-07-10"},
        )

    result = _run(call, server=params)
    assert result.structured_content["computation"]["due_date"] == "2026-09-07"
