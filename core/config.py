"""Runtime configuration, read from environment variables (prefix ``OPENBURO_``)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENBURO_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://openburo:openburo@localhost:5432/openburo"
    packs_dir: Path = REPO_ROOT / "packs"
    # Comma-separated pack ids to load. Empty means: load every pack in packs_dir.
    enabled_packs: str = ""

    def enabled_pack_ids(self) -> set[str] | None:
        ids = {p.strip() for p in self.enabled_packs.split(",") if p.strip()}
        return ids or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
