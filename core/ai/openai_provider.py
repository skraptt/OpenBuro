"""OpenAI-compatible provider (OpenAI itself, or a local Ollama server)."""

import json
from typing import Any

import openai

from core.ai.base import (
    AIConfigError,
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
    openai.RateLimitError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.InternalServerError,
)

OLLAMA_DEFAULT_URL = "http://localhost:11434/v1"


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        name: str,
        model: str,
        external: bool,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 120.0,
        client: openai.OpenAI | None = None,
    ) -> None:
        if not model:
            raise AIConfigError(f"{name}: set OPENBURO_AI_MODEL (no default model)")
        self.name = name
        self.model = model
        self.external = external
        self._client = client or openai.OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def structured(
        self, *, system: str, user: str, schema: type[T], max_tokens: int = 4096
    ) -> StructuredResult[T]:
        try:
            completion = self._client.chat.completions.parse(
                model=self.model,
                max_completion_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format=schema,
            )
        except TRANSIENT as exc:
            raise AITransientError(f"{self.name}: {type(exc).__name__}") from exc
        except openai.APIStatusError as exc:
            raise AIError(f"{self.name}: HTTP {exc.status_code} ({type(exc).__name__})") from exc
        except (openai.LengthFinishReasonError, openai.ContentFilterFinishReasonError) as exc:
            raise AIError(f"{self.name}: {type(exc).__name__}") from exc

        message = completion.choices[0].message
        if message.refusal:
            raise AIRefusedError()
        if message.parsed is None:
            raise AIError(f"{self.name}: no structured output in the response")
        usage = completion.usage
        return StructuredResult(
            output=message.parsed,
            provider=self.name,
            model=completion.model or self.model,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    def chat(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        max_tokens: int = 8192,
    ) -> ChatTurn:
        wire: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            wire.extend(_to_openai(m))
        try:
            completion = self._client.chat.completions.create(
                model=self.model,
                max_completion_tokens=max_tokens,
                messages=wire,  # type: ignore[arg-type]
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.input_schema,
                        },
                    }
                    for t in tools
                ],
            )
        except TRANSIENT as exc:
            raise AITransientError(f"{self.name}: {type(exc).__name__}") from exc
        except openai.APIStatusError as exc:
            raise AIError(f"{self.name}: HTTP {exc.status_code} ({type(exc).__name__})") from exc

        choice = completion.choices[0]
        message = choice.message
        if message.refusal:
            raise AIRefusedError()
        if choice.finish_reason == "length":
            raise AIError(f"{self.name}: output truncated")
        calls = []
        for call in message.tool_calls or []:
            if call.type != "function":
                continue
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
            calls.append(ToolCall(call.id, call.function.name, arguments))
        usage = completion.usage
        return ChatTurn(
            text=message.content or "",
            tool_calls=calls,
            provider=self.name,
            model=completion.model or self.model,
            raw=message.model_dump(exclude_none=True, exclude={"refusal", "annotations", "audio"}),
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )


def _to_openai(message: ChatMessage) -> list[dict[str, Any]]:
    if message.role == "user":
        return [{"role": "user", "content": message.text}]
    if message.role == "assistant":
        assert message.turn is not None
        raw: dict[str, Any] = message.turn.raw
        return [raw]
    return [
        {"role": "tool", "tool_call_id": r.call_id, "content": r.content} for r in message.results
    ]
