"""Knowledge servers (legislation, case law) over MCP, for the assistant's tool calls.

Packs name their servers (``JurisdictionPack.knowledge_servers``). The assistant lists
their tools, offers them to the model, and runs the calls the model makes. What goes
to a server is only what the model writes as tool arguments: search terms built from
the redacted question, so placeholders instead of personal data.
"""

import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from core.ai.base import AIError, ToolSpec
from core.packs.interface import MCPServerConfig
from core.packs.loader import LoadedPack

MAX_RESULT_CHARS = 20_000
TOOL_NAME = re.compile(r"[^A-Za-z0-9_-]")
TIMEOUT = httpx2.Timeout(30.0, read=120.0)


class KnowledgeServerError(AIError):
    """A knowledge server could not be reached or answered with a protocol error."""

    reason = "knowledge"

    def __init__(self) -> None:
        super().__init__("knowledge server unavailable")


@dataclass(frozen=True)
class KnowledgeTool:
    spec: ToolSpec  # as offered to the model: "<server>__<tool>"
    server: str
    tool: str
    client: Any  # mcp.Client


def knowledge_configs(packs: dict[str, LoadedPack]) -> list[MCPServerConfig]:
    configs = []
    for loaded in packs.values():
        try:
            servers = loaded.pack.knowledge_servers()
        except Exception:  # a pack bug must not break the assistant
            continue
        configs += [c for c in servers if c.transport == "http" and c.url]
    return configs


def _tool_name(server: str, tool: str) -> str:
    return TOOL_NAME.sub("_", f"{server}__{tool}")[:64]


@asynccontextmanager
async def open_tools(
    configs: list[MCPServerConfig], targets: dict[str, Any] | None = None
) -> AsyncIterator[dict[str, KnowledgeTool]]:
    """Connect to every server and list its tools. ``targets`` (tests) maps a server
    name to an in-process MCP server used instead of its URL."""
    tools: dict[str, KnowledgeTool] = {}
    async with AsyncExitStack() as stack:
        for config in configs:
            target: Any
            if targets and config.name in targets:
                target = targets[config.name]
            else:
                http = await stack.enter_async_context(
                    httpx2.AsyncClient(headers=config.headers, timeout=TIMEOUT)
                )
                assert config.url is not None
                target = streamable_http_client(config.url, http_client=http)
            client = await stack.enter_async_context(Client(target))
            listed = await client.list_tools()
            for tool in listed.tools:
                hints = tool.annotations
                if hints is not None and hints.destructive_hint:
                    continue  # knowledge servers are read-only; skip anything that writes
                name = _tool_name(config.name, tool.name)
                spec = ToolSpec(
                    name=name,
                    description=f"[{config.title or config.name}] {tool.description or ''}".strip(),
                    input_schema=tool.input_schema,
                )
                tools[name] = KnowledgeTool(spec, config.name, tool.name, client)
        yield tools


async def call_tool(tool: KnowledgeTool, arguments: dict[str, Any]) -> tuple[str, bool]:
    """Run one call; returns (text for the model, is_error). Never raises."""
    try:
        result = await tool.client.call_tool(tool.tool, arguments)
    except Exception as exc:
        return f"tool call failed: {type(exc).__name__}", True
    text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + "\n[…truncated]"
    return text or "(no text)", bool(result.is_error)
