"""Provider-agnostic interface to a language model.

The rest of the core sees two calls:
- ``LLMProvider.structured``: a system prompt and one user message in, an instance of a
  Pydantic model out (classification, summaries, drafts);
- ``LLMProvider.chat``: one turn of a conversation in which the model may call tools
  (questions about a matter, answered with legislation from a knowledge server).
Each provider maps its SDK's errors onto the small hierarchy below.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class AIError(Exception):
    """A model call failed. Messages are written by us and never contain document content."""


class AIConfigError(AIError):
    """The AI settings are inconsistent (e.g. an external provider without opt-in)."""


class AIRefusedError(AIError):
    """The model (and its fallback, if any) declined the request. Not worth retrying."""

    def __init__(self, category: str | None = None) -> None:
        super().__init__(f"model declined the request (category: {category or 'unknown'})")
        self.category = category


class AITransientError(AIError):
    """Rate limit, timeout, connection or server error: retry later."""


@dataclass(frozen=True)
class StructuredResult[R: BaseModel]:
    output: R
    provider: str
    model: str  # the model that actually answered (may be a server-side fallback)
    input_tokens: int | None = None
    output_tokens: int | None = None
    fallback_used: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call. ``name``: letters, digits, ``_`` and ``-`` only."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class ChatTurn:
    """One answer of the model: text and/or tool calls.

    ``raw`` is the provider's own form of this assistant message. It is sent back
    unchanged on the next request (some providers require their own blocks, e.g.
    thinking, to be echoed exactly).
    """

    text: str
    tool_calls: list[ToolCall]
    provider: str
    model: str
    raw: Any = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    fallback_used: bool = False


@dataclass(frozen=True)
class ChatMessage:
    """A message of the conversation, in a form every provider can translate."""

    role: Literal["user", "assistant", "tool_results"]
    text: str = ""
    turn: ChatTurn | None = None  # for "assistant"
    results: list[ToolResult] = field(default_factory=list)  # for "tool_results"

    @classmethod
    def user(cls, text: str) -> "ChatMessage":
        return cls("user", text=text)

    @classmethod
    def assistant(cls, turn: ChatTurn) -> "ChatMessage":
        return cls("assistant", turn=turn)

    @classmethod
    def tool_results(cls, results: list[ToolResult]) -> "ChatMessage":
        return cls("tool_results", results=results)


class LLMProvider(Protocol):
    name: str  # "anthropic", "openai", "ollama", "fake"
    model: str
    # True if calling this provider sends data to a third party (needs explicit opt-in).
    external: bool

    def structured(
        self, *, system: str, user: str, schema: type[T], max_tokens: int = 4096
    ) -> StructuredResult[T]: ...

    def chat(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        max_tokens: int = 8192,
    ) -> ChatTurn:
        """One model turn. Raises AIRefusedError / AITransientError / AIError."""
        ...
