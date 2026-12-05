from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

PACK_ID_PATTERN = r"^[a-z]{2}(-[a-z0-9]+)*$"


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
