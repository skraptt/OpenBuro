"""OpenAI-compatible provider (OpenAI itself, or a local Ollama server)."""

import openai

from core.ai.base import (
    AIConfigError,
    AIError,
    AIRefusedError,
    AITransientError,
    StructuredResult,
    T,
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
        except (
            openai.RateLimitError,
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.InternalServerError,
        ) as exc:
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
