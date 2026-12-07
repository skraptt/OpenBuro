"""Discover, import and validate jurisdiction packs from a directory.

Layout: ``<packs_dir>/<id>/manifest.yaml`` plus a Python package (``__init__.py``)
containing the entrypoint named in the manifest. Each pack is imported as
``openburo_packs.<id>`` so relative imports inside a pack work and packs can
live outside this repository.
"""

import importlib
import importlib.util
import sys
import types
from dataclasses import dataclass
from pathlib import Path

from core.packs.interface import JurisdictionPack
from core.packs.manifest import INTERFACE_VERSION, ManifestError, PackManifest, read_manifest

NAMESPACE = "openburo_packs"


class PackLoadError(Exception):
    pass


@dataclass(frozen=True)
class LoadedPack:
    manifest: PackManifest
    pack: JurisdictionPack
    path: Path


def _ensure_namespace() -> None:
    if NAMESPACE not in sys.modules:
        ns = types.ModuleType(NAMESPACE)
        ns.__path__ = []
        sys.modules[NAMESPACE] = ns


def _import_pack_package(pack_dir: Path, pack_id: str) -> str:
    _ensure_namespace()
    package_name = f"{NAMESPACE}.{pack_id.replace('-', '_')}"
    if package_name in sys.modules:
        return package_name
    init = pack_dir / "__init__.py"
    if not init.is_file():
        raise PackLoadError(f"{pack_dir}: missing __init__.py")
    spec = importlib.util.spec_from_file_location(
        package_name, init, submodule_search_locations=[str(pack_dir)]
    )
    if spec is None or spec.loader is None:
        raise PackLoadError(f"{pack_dir}: cannot import pack package")
    module = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        del sys.modules[package_name]
        raise PackLoadError(f"{pack_dir}: import failed: {exc}") from exc
    return package_name


def load_pack(pack_dir: Path) -> LoadedPack:
    try:
        manifest = read_manifest(pack_dir / "manifest.yaml")
    except ManifestError as exc:
        raise PackLoadError(str(exc)) from exc
    if manifest.interface_version > INTERFACE_VERSION:
        raise PackLoadError(
            f"{pack_dir}: written for pack interface v{manifest.interface_version}, this"
            f" OpenBüro supports up to v{INTERFACE_VERSION}: update OpenBüro"
        )
    if manifest.id != pack_dir.name:
        raise PackLoadError(
            f"{pack_dir}: manifest id '{manifest.id}' must match the directory name"
        )

    package_name = _import_pack_package(pack_dir, manifest.id)
    module_path, attr = manifest.entrypoint.split(":")
    try:
        module = importlib.import_module(f"{package_name}.{module_path}")
        target = getattr(module, attr)
    except (ImportError, AttributeError) as exc:
        raise PackLoadError(f"{pack_dir}: entrypoint '{manifest.entrypoint}' not found") from exc

    pack = target() if isinstance(target, type) else target
    if not isinstance(pack, JurisdictionPack):
        raise PackLoadError(f"{pack_dir}: entrypoint does not implement JurisdictionPack")
    if pack.id != manifest.id:
        raise PackLoadError(f"{pack_dir}: pack.id '{pack.id}' != manifest id '{manifest.id}'")
    return LoadedPack(manifest=manifest, pack=pack, path=pack_dir)


def discover(packs_dir: Path, enabled: set[str] | None = None) -> dict[str, LoadedPack]:
    """Load every pack in ``packs_dir`` (or only ``enabled`` ones). Fails loudly on a bad pack."""
    if not packs_dir.is_dir():
        raise PackLoadError(f"packs directory not found: {packs_dir}")
    candidates = sorted(p for p in packs_dir.iterdir() if (p / "manifest.yaml").is_file())
    if enabled is not None:
        missing = enabled - {p.name for p in candidates}
        if missing:
            raise PackLoadError(f"enabled packs not found: {', '.join(sorted(missing))}")
        candidates = [p for p in candidates if p.name in enabled]
    return {p.name: load_pack(p) for p in candidates}
