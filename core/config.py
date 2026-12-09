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

    # --- Web interface (M4) ---
    # Times are shown in this time zone; the language is used until a user picks one.
    timezone: str = "Europe/Istanbul"
    default_language: Literal["tr", "de", "en"] = "tr"

    # --- Login (M4) ---
    # Required by the API: encrypts TOTP secrets at rest. Generate one with
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    # and keep it: changing it makes every two-factor setup unreadable.
    secret_key: SecretStr = SecretStr("")
    session_idle_minutes: int = 30
    session_max_hours: int = 12
    # Send the session cookie over HTTPS only. Turn off only for local development.
    cookie_secure: bool = True
    login_max_failures: int = 5  # per account, then a temporary lock
    login_lock_minutes: int = 15
    login_ip_limit: int = 30  # attempts per IP address per 10 minutes

    # --- MCP server for the firm's data (M5, docs/assistant.md). Off unless the firm opts in:
    # its clients are usually external AI assistants. ---
    mcp_enabled: bool = False
    # Replace personal data with placeholders in what the MCP server returns.
    mcp_redact: bool = True
    mcp_token_max_days: int = 365

    # --- Voicemail transcription (M6). Local faster-whisper; needs the "voice" extra. ---
    transcribe_enabled: bool = False
    # A faster-whisper model name ("small", "medium", "large-v3", ...) or a local directory.
    whisper_model: str = "small"
    # Where downloaded models are kept (a volume in Docker).
    whisper_model_dir: Path = REPO_ROOT / "data" / "models"
    # Empty: detect the language of each recording.
    whisper_language: str = ""
    transcribe_max_minutes: int = 15

    # --- Backups (docs/operations.md). The passphrase encrypts every backup: keep it
    # somewhere safe outside the server; without it a backup cannot be read. ---
    backup_dir: Path = REPO_ROOT / "backups"
    backup_passphrase: SecretStr = SecretStr("")
    backup_keep: int = 14  # newest backups kept; older ones are deleted
    backup_time: str = "02:30"  # local time (OPENBURO_TIMEZONE) of the nightly backup
    # Also back up the HTTPS certificate authority and the .env file, if mounted here.
    backup_caddy_dir: Path | None = None
    backup_env_file: Path | None = None

    # --- Worker ---
    worker_max_attempts: int = 5
    worker_idle_seconds: float = 5.0

    def enabled_pack_ids(self) -> set[str] | None:
        ids = {p.strip() for p in self.enabled_packs.split(",") if p.strip()}
        return ids or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
