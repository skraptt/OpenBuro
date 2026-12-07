from datetime import date
from pathlib import Path

import pytest

from core.config import REPO_ROOT
from core.packs.conformance import check_pack, main
from core.packs.interface import DeadlineExample
from core.packs.loader import LoadedPack, PackLoadError, discover, load_pack
from tests.test_packs import VALID_MANIFEST, _write_pack


@pytest.mark.parametrize("pack_id", sorted(discover(REPO_ROOT / "packs")))
def test_repository_packs_conform(pack_id: str) -> None:
    loaded = discover(REPO_ROOT / "packs")[pack_id]
    for year in (2026, 2027, 2028):
        assert check_pack(loaded, year=year) == []


def test_cli_passes_on_the_repository() -> None:
    assert main(["conformance", str(REPO_ROOT / "packs")]) == 0


def test_broken_examples_are_reported() -> None:
    loaded = discover(REPO_ROOT / "packs")["tr"]
    rule = loaded.pack.deadline_rules()[0]

    class Broken:
        id = "tr"

        def __getattr__(self, name: str) -> object:
            return getattr(loaded.pack, name)

        def deadline_rules(self) -> list[object]:
            wrong = DeadlineExample(trigger=date(2026, 12, 7), due=date(2030, 1, 1))
            return [rule.model_copy(update={"examples": [wrong]})]

    problems = check_pack(LoadedPack(loaded.manifest, Broken(), loaded.path))  # type: ignore[arg-type]
    assert any("expects 2030-01-01" in p for p in problems)


def test_pack_for_a_newer_interface_is_refused(tmp_path: Path) -> None:
    manifest = VALID_MANIFEST.format(id="xz", entrypoint="pack:Pack") + "interface_version: 99\n"
    _write_pack(tmp_path, "xz", manifest=manifest)
    with pytest.raises(PackLoadError, match="v99"):
        load_pack(tmp_path / "xz")


def test_unknown_time_zone_is_refused(tmp_path: Path) -> None:
    manifest = VALID_MANIFEST.format(id="xy", entrypoint="pack:Pack") + "timezone: Mars/Olympus\n"
    _write_pack(tmp_path, "xy", manifest=manifest)
    with pytest.raises(PackLoadError, match="time zone"):
        load_pack(tmp_path / "xy")
