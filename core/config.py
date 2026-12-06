"""Runtime configuration, read from environment variables (prefix ``OPENBURO_``)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent

AIProviderName = Literal["none", "anthropic", "openai", "ollama", "fake"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENBURO_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://openburo:openburo@localhost:5432/openburo"
    packs_dir: Path = REPO_ROOT / "packs"
    # Comma-separated pack ids to load. Empty means: load every pack in packs_dir.
    enabled_packs: str = ""
    # Attachments and uploaded files live here, on the firm's own server.
    storage_dir: Path = REPO_ROOT / "data" / "files"

    # --- E-mail (IMAP, read-only). Empty host = no mailbox polling. ---
    imap_host: str = ""
    imap_port: int = 993
    imap_ssl: bool = True
    imap_user: str = ""
    imap_password: SecretStr = SecretStr("")
    imap_folder: str = "INBOX"
    # Stored as InboundItem.source; identifies the mailbox in the cursor table.
    imap_source: str = "office-mailbox"
    imap_poll_seconds: int = 120

    # --- AI. Off by default: without a provider the lawyer classifies by hand. ---
    ai_provider: AIProviderName = "none"
    ai_model: str = ""  # empty = the provider's default
    ai_base_url: str = ""  # OpenAI-compatible endpoint, e.g. http://ollama:11434/v1
    ai_api_key: SecretStr = SecretStr("")  # empty = the SDK reads its own env variable
    # Sending client data to a third-party service needs this explicit opt-in (CLAUDE.md §8).
    ai_allow_external: bool = False
    # Replace personal data with placeholders before anything is sent to a model.
    ai_redact: bool = True
    ai_effort: Literal["low", "medium", "high"] = "low"
    ai_timeout_seconds: float = 120.0

    # --- Worker ---
    worker_max_attempts: int = 5
    worker_idle_seconds: float = 5.0

    def enabled_pack_ids(self) -> set[str] | None:
        ids = {p.strip() for p in self.enabled_packs.split(",") if p.strip()}
        return ids or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
