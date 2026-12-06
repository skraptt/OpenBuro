"""Anthropic (Claude) provider, via the official ``anthropic`` SDK and structured outputs."""

from typing import Literal

import anthropic

from core.ai.base import (
    AIError,
    AIRefusedError,
    AITransientError,
    StructuredResult,
    T,
)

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
        except (
            anthropic.RateLimitError,
            anthropic.APITimeoutError,
            anthropic.APIConnectionError,
            anthropic.InternalServerError,
        ) as exc:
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
