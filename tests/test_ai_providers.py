from types import SimpleNamespace
from typing import Any, Literal

import anthropic
import httpx2
import pytest
from pydantic import BaseModel, SecretStr

from core.ai.anthropic_provider import FALLBACK_BETA, AnthropicProvider
from core.ai.base import AIConfigError, AIError, AIRefusedError, AITransientError
from core.ai.factory import build_provider
from core.ai.openai_provider import OpenAICompatibleProvider
from core.config import Settings


class Out(BaseModel):
    answer: str


class _Recorder:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.kwargs: dict[str, Any] = {}

    def parse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def _anthropic(response: Any = None, error: Exception | None = None) -> tuple[Any, _Recorder]:
    recorder = _Recorder(response, error)
    client = SimpleNamespace(beta=SimpleNamespace(messages=recorder))
    return AnthropicProvider(client=client), recorder  # type: ignore[arg-type]


def _anthropic_response(stop_reason: str = "end_turn", **extra: Any) -> Any:
    usage = SimpleNamespace(input_tokens=100, output_tokens=20, iterations=extra.pop("its", None))
    return SimpleNamespace(
        stop_reason=stop_reason,
        stop_details=extra.pop("stop_details", None),
        parsed_output=extra.pop("parsed", Out(answer="ok")),
        model=extra.pop("model", "claude-opus-5-5"),
        usage=usage,
    )


def test_anthropic_request_shape() -> None:
    provider, recorder = _anthropic(_anthropic_response())
    result = provider.structured(system="sys", user="usr", schema=Out)
    assert result.output == Out(answer="ok")
    assert (result.input_tokens, result.output_tokens) == (100, 20)
    assert recorder.kwargs["model"] == "claude-opus-5-5"
    assert recorder.kwargs["output_format"] is Out
    assert recorder.kwargs["output_config"] == {"effort": "low"}
    assert recorder.kwargs["fallbacks"] == "default"
    assert recorder.kwargs["betas"] == [FALLBACK_BETA]
    assert recorder.kwargs["messages"] == [{"role": "user", "content": "usr"}]


def test_anthropic_reports_fallback_model() -> None:
    its = [SimpleNamespace(type="message"), SimpleNamespace(type="fallback_message")]
    provider, _ = _anthropic(_anthropic_response(its=its, model="claude-opus-4-8"))
    result = provider.structured(system="s", user="u", schema=Out)
    assert result.fallback_used and result.model == "claude-opus-4-8"


def test_anthropic_refusal() -> None:
    details = SimpleNamespace(category="cyber")
    provider, _ = _anthropic(_anthropic_response("refusal", stop_details=details, parsed=None))
    with pytest.raises(AIRefusedError) as info:
        provider.structured(system="s", user="u", schema=Out)
    assert info.value.category == "cyber"


def test_anthropic_truncated_output() -> None:
    provider, _ = _anthropic(_anthropic_response("max_tokens", parsed=None))
    with pytest.raises(AIError):
        provider.structured(system="s", user="u", schema=Out)


def test_anthropic_transient_errors() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    provider, _ = _anthropic(error=anthropic.APIConnectionError(request=request))
    with pytest.raises(AITransientError):
        provider.structured(system="s", user="u", schema=Out)


def test_openai_compatible_refusal_and_success() -> None:
    def completion(refusal: str | None, parsed: Any) -> Any:
        message = SimpleNamespace(refusal=refusal, parsed=parsed)
        usage = SimpleNamespace(prompt_tokens=7, completion_tokens=3)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage, model="m")

    recorder = _Recorder(completion(None, Out(answer="ok")))
    client: Any = SimpleNamespace(chat=SimpleNamespace(completions=recorder))
    provider = OpenAICompatibleProvider(name="ollama", model="m", external=False, client=client)
    assert provider.structured(system="s", user="u", schema=Out).output.answer == "ok"
    assert recorder.kwargs["response_format"] is Out
    assert recorder.kwargs["messages"][0] == {"role": "system", "content": "s"}

    recorder.response = completion("no", None)
    with pytest.raises(AIRefusedError):
        provider.structured(system="s", user="u", schema=Out)


def test_ai_is_off_by_default() -> None:
    assert Settings().ai_provider == "none"
    assert build_provider(Settings()) is None


@pytest.mark.parametrize("name", ["anthropic", "openai"])
def test_external_providers_need_opt_in(name: Literal["anthropic", "openai"]) -> None:
    with pytest.raises(AIConfigError, match="ALLOW_EXTERNAL"):
        build_provider(Settings(ai_provider=name, ai_model="m"))


def test_anthropic_with_opt_in() -> None:
    provider = build_provider(
        Settings(ai_provider="anthropic", ai_allow_external=True, ai_api_key=SecretStr("k"))
    )
    assert provider is not None
    assert (provider.name, provider.model, provider.external) == (
        "anthropic",
        "claude-opus-5-5",
        True,
    )


def test_ollama_is_local_but_needs_a_model() -> None:
    with pytest.raises(AIConfigError, match="AI_MODEL"):
        build_provider(Settings(ai_provider="ollama"))
    provider = build_provider(Settings(ai_provider="ollama", ai_model="llama"))
    assert provider is not None and not provider.external


def test_fake_provider_cannot_be_configured() -> None:
    with pytest.raises(AIConfigError):
        build_provider(Settings(ai_provider="fake"))
