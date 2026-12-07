"""Provider-agnostic interface to a language model.

The rest of the core only sees ``LLMProvider.structured``: send a system prompt and
one user message, get back an instance of a Pydantic model. Each provider maps its
SDK's errors onto the small hierarchy below.
"""

from dataclasses import dataclass
from typing import Protocol, TypeVar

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


class LLMProvider(Protocol):
    name: str  # "anthropic", "openai", "ollama", "fake"
    model: str
    # True if calling this provider sends data to a third party (needs explicit opt-in).
    external: bool

    def structured(
        self, *, system: str, user: str, schema: type[T], max_tokens: int = 4096
    ) -> StructuredResult[T]: ...
