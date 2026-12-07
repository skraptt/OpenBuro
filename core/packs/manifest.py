from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

PACK_ID_PATTERN = r"^[a-z]{2}(-[a-z0-9]+)*$"
# Version of the JurisdictionPack interface this core implements. A pack declares the
# version it was written for; the loader refuses packs written for a newer interface.
INTERFACE_VERSION = 1


class ManifestError(Exception):
    pass


class PackManifest(BaseModel):
    """Contents of ``packs/<id>/manifest.yaml``."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=PACK_ID_PATTERN)  # "tr", "de", "de-by"
    name: str
    country: str = Field(pattern=r"^[A-Z]{2}$")  # ISO 3166-1 alpha-2
    languages: list[str] = Field(min_length=1)  # BCP 47, e.g. ["tr"]
    version: str
    maintainer: str
    license: str | None = None
    # "<module>:<attribute>" inside the pack directory, e.g. "pack:TurkeyPack".
    entrypoint: str = Field(pattern=r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")
    interface_version: int = Field(default=1, ge=1)
    # IANA time zone of the jurisdiction's courts, e.g. "Europe/Istanbul". Used to turn
    # the time something arrived into the local calendar day.
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {value!r}") from exc
        return value


def read_manifest(path: Path) -> PackManifest:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"{path}: cannot read manifest: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError(f"{path}: manifest must be a mapping")
    try:
        return PackManifest.model_validate(raw)
    except ValidationError as exc:
        raise ManifestError(f"{path}: invalid manifest:\n{exc}") from exc
