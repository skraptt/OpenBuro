"""Anthropic (Claude) provider, via the official ``anthropic`` SDK and structured outputs."""

from typing import Any, Literal

import anthropic
from anthropic.types.beta import BetaMessageParam, BetaToolParam

from core.ai.base import (
    AIError,
    AIRefusedError,
    AITransientError,
    ChatMessage,
    ChatTurn,
    StructuredResult,
    T,
    ToolCall,
    ToolSpec,
)

TRANSIENT = (
    anthropic.RateLimitError,
    anthropic.APITimeoutError,
    anthropic.APIConnectionError,
    anthropic.InternalServerError,
)
# Model-internal blocks that must not be echoed from before a mid-output fallback.
_BEFORE_FALLBACK_DROP = {"thinking", "redacted_thinking", "tool_use"}

DEFAULT_MODEL = "claude-opus-5-5"
# If the model's safety classifiers decline a (benign) request, the API retries it on a
# fallback model it picks by refusal category, inside the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"
    external = True

    def __init__(
        self,
        *,
        model: str = "",
        api_key: str | None = None,
        effort: Literal["low", "medium", "high"] = "low",
        timeout: float = 120.0,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.model = model or DEFAULT_MODEL
        self.effort = effort
        # api_key=None lets the SDK resolve ANTHROPIC_API_KEY / its own credentials.
        self._client = client or anthropic.Anthropic(api_key=api_key, timeout=timeout)

    def structured(
        self, *, system: str, user: str, schema: type[T], max_tokens: int = 4096
    ) -> StructuredResult[T]:
        try:
            response = self._client.beta.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config={"effort": self.effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except TRANSIENT as exc:
            raise AITransientError(f"anthropic: {type(exc).__name__}") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"anthropic: HTTP {exc.status_code} ({type(exc).__name__})") from exc

        if response.stop_reason == "refusal":
            details = response.stop_details
            raise AIRefusedError(getattr(details, "category", None) if details else None)
        if response.stop_reason == "max_tokens":
            raise AIError("anthropic: output truncated at max_tokens")
        parsed = response.parsed_output
        if parsed is None:
            raise AIError("anthropic: no structured output in the response")
        iterations = response.usage.iterations or []
        return StructuredResult(
            output=parsed,
            provider=self.name,
            model=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            fallback_used=any(i.type == "fallback_message" for i in iterations),
        )

    def chat(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        max_tokens: int = 8192,
    ) -> ChatTurn:
        wire_tools: list[BetaToolParam] = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in tools
        ]
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[_to_anthropic(m) for m in messages],
                tools=wire_tools,
                output_config={"effort": self.effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except TRANSIENT as exc:
            raise AITransientError(f"anthropic: {type(exc).__name__}") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"anthropic: HTTP {exc.status_code} ({type(exc).__name__})") from exc

        if response.stop_reason == "refusal":
            details = response.stop_details
            raise AIRefusedError(getattr(details, "category", None) if details else None)
        if response.stop_reason == "max_tokens":
            raise AIError("anthropic: output truncated at max_tokens")
        blocks = _echoable(list(response.content))
        iterations = response.usage.iterations or []
        return ChatTurn(
            text="".join(b.text for b in blocks if b.type == "text"),
            tool_calls=[
                ToolCall(b.id, b.name, dict(b.input)) for b in blocks if b.type == "tool_use"
            ],
            provider=self.name,
            model=response.model,
            raw=blocks,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            fallback_used=any(i.type == "fallback_message" for i in iterations),
        )


def _echoable(blocks: list[Any]) -> list[Any]:
    """The assistant content to send back: unchanged, except that after a mid-output
    fallback the declined model's thinking and tool calls before the last ``fallback``
    block are left out (the ``fallback`` block itself stays where it was)."""
    last = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
    return [b for i, b in enumerate(blocks) if i >= last or b.type not in _BEFORE_FALLBACK_DROP]


def _to_anthropic(message: ChatMessage) -> BetaMessageParam:
    if message.role == "user":
        return {"role": "user", "content": message.text}
    if message.role == "assistant":
        assert message.turn is not None
        return {"role": "assistant", "content": message.turn.raw}
    # All results of one turn in a single user message.
    return {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": r.call_id,
                "content": r.content,
                "is_error": r.is_error,
            }
            for r in message.results
        ],
    }
