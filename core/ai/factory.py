"""Build the configured provider, enforcing the external-service opt-in (CLAUDE.md §8)."""

from core.ai.base import AIConfigError, LLMProvider
from core.config import Settings


def build_provider(settings: Settings) -> LLMProvider | None:
    """The firm's provider, or None when AI is off. Raises AIConfigError on unsafe settings."""
    name = settings.ai_provider
    api_key = settings.ai_api_key.get_secret_value() or None
    provider: LLMProvider
    if name == "none":
        return None
    if name == "fake":
        raise AIConfigError("the fake provider exists for tests only")
    if name == "anthropic":
        from core.ai.anthropic_provider import AnthropicProvider

        _require_external_opt_in(settings, name)
        provider = AnthropicProvider(
            model=settings.ai_model,
            api_key=api_key,
            effort=settings.ai_effort,
            timeout=settings.ai_timeout_seconds,
        )
    elif name == "openai":
        from core.ai.openai_provider import OpenAICompatibleProvider

        _require_external_opt_in(settings, name)
        provider = OpenAICompatibleProvider(
            name=name,
            model=settings.ai_model,
            external=True,
            base_url=settings.ai_base_url or None,
            api_key=api_key,
            timeout=settings.ai_timeout_seconds,
        )
    else:  # ollama: a model server the firm runs itself
        from core.ai.openai_provider import OLLAMA_DEFAULT_URL, OpenAICompatibleProvider

        provider = OpenAICompatibleProvider(
            name=name,
            model=settings.ai_model,
            external=False,
            base_url=settings.ai_base_url or OLLAMA_DEFAULT_URL,
            api_key=api_key or "ollama",  # the SDK insists on a key; Ollama ignores it
            timeout=settings.ai_timeout_seconds,
        )
    return provider


def _require_external_opt_in(settings: Settings, name: str) -> None:
    if not settings.ai_allow_external:
        raise AIConfigError(
            f"AI provider '{name}' sends data to an external service: set"
            " OPENBURO_AI_ALLOW_EXTERNAL=true to opt in, or use 'ollama' or 'none'"
        )
