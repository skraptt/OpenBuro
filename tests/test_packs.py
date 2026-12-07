"""Pack loader and the TR stub pack, no database."""

from datetime import date
from pathlib import Path

import pytest

from core.config import REPO_ROOT
from core.packs.interface import Holiday, HolidayKind, JurisdictionPack
from core.packs.loader import PackLoadError, discover, load_pack

VALID_MANIFEST = """\
id: {id}
name: Testland
country: XT
languages: [en]
version: 0.0.1
maintainer: tests
entrypoint: {entrypoint}
"""

VALID_PACK = """\
class Pack:
    id = "{id}"
    def sources(self): return []
    def deadline_rules(self): return []
    def holidays(self, year, region=None): return []
    def classify_hints(self, item): return None
    def knowledge_servers(self): return []
    def redaction_patterns(self): return []
    def compute_deadline(self, rule_id, trigger_date, context): raise KeyError(rule_id)
    def estimate_service_date(self, item): return None
    def normalize_file_number(self, value): return value
"""


def _write_pack(
    root: Path,
    pack_id: str,
    *,
    manifest: str | None = None,
    code: str | None = None,
    entrypoint: str = "pack:Pack",
) -> Path:
    pack_dir = root / pack_id
    pack_dir.mkdir()
    (pack_dir / "__init__.py").write_text("")
    (pack_dir / "manifest.yaml").write_text(
        manifest
        if manifest is not None
        else VALID_MANIFEST.format(id=pack_id, entrypoint=entrypoint)
    )
    (pack_dir / "pack.py").write_text(code if code is not None else VALID_PACK.format(id=pack_id))
    return pack_dir


def test_repository_packs_load() -> None:
    packs = discover(REPO_ROOT / "packs")
    assert "tr" in packs
    tr = packs["tr"]
    assert tr.manifest.country == "TR"
    assert isinstance(tr.pack, JurisdictionPack)
    assert {r.id for r in tr.pack.deadline_rules()} >= {"hmk.istinaf", "iik.odeme_emrine_itiraz"}


def test_valid_external_pack_loads(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xa")
    loaded = load_pack(tmp_path / "xa")
    assert loaded.pack.id == "xa"
    assert loaded.manifest.languages == ["en"]


def test_enabled_filter(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xb")
    _write_pack(tmp_path, "xc")
    assert set(discover(tmp_path, {"xc"})) == {"xc"}


def test_enabled_pack_that_does_not_exist(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xd")
    with pytest.raises(PackLoadError, match="not found: zz"):
        discover(tmp_path, {"zz"})


def test_manifest_missing_field(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xe", manifest="id: xe\nname: X\n")
    with pytest.raises(PackLoadError, match="invalid manifest"):
        load_pack(tmp_path / "xe")


def test_manifest_unknown_field_rejected(tmp_path: Path) -> None:
    manifest = VALID_MANIFEST.format(id="xf", entrypoint="pack:Pack") + "typo_field: 1\n"
    _write_pack(tmp_path, "xf", manifest=manifest)
    with pytest.raises(PackLoadError, match="invalid manifest"):
        load_pack(tmp_path / "xf")


def test_manifest_not_yaml_mapping(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xg", manifest="- just\n- a list\n")
    with pytest.raises(PackLoadError, match="must be a mapping"):
        load_pack(tmp_path / "xg")


def test_manifest_id_must_match_directory(tmp_path: Path) -> None:
    manifest = VALID_MANIFEST.format(id="zz", entrypoint="pack:Pack")
    _write_pack(tmp_path, "xh", manifest=manifest)
    with pytest.raises(PackLoadError, match="must match the directory name"):
        load_pack(tmp_path / "xh")


def test_missing_entrypoint(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xi", entrypoint="pack:DoesNotExist")
    with pytest.raises(PackLoadError, match="entrypoint 'pack:DoesNotExist' not found"):
        load_pack(tmp_path / "xi")


def test_entrypoint_not_implementing_interface(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xj", code="class Pack:\n    id = 'xj'\n")
    with pytest.raises(PackLoadError, match="does not implement JurisdictionPack"):
        load_pack(tmp_path / "xj")


def test_pack_id_must_match_manifest(tmp_path: Path) -> None:
    _write_pack(tmp_path, "xk", code=VALID_PACK.format(id="nope"))
    with pytest.raises(PackLoadError, match=r"pack\.id 'nope'"):
        load_pack(tmp_path / "xk")


def test_pack_import_error_is_reported(tmp_path: Path) -> None:
    pack_dir = _write_pack(tmp_path, "xl")
    (pack_dir / "__init__.py").write_text("raise RuntimeError('boom')\n")
    with pytest.raises(PackLoadError, match="import failed: boom"):
        load_pack(pack_dir)


def test_holiday_period_model() -> None:
    recess = Holiday(
        name="Adli tatil",
        start=date(2027, 7, 20),
        end=date(2027, 8, 31),
        kind=HolidayKind.COURT_RECESS,
    )
    assert recess.kind is HolidayKind.COURT_RECESS
