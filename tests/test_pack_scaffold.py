"""The pack skeleton: it loads, passes conformance, and contains no legal content."""

from datetime import date
from pathlib import Path

import pytest

from core.packs import scaffold
from core.packs.conformance import check_pack
from core.packs.interface import DeadlineContext
from core.packs.loader import load_pack


def _create(tmp_path: Path, pack_id: str = "xx", **overrides: str) -> Path:
    values = {
        "name": "Exampleland",
        "country": "XX",
        "language": "xx",
        "timezone": "Europe/Vienna",
    } | overrides
    return scaffold.create(tmp_path, pack_id, **values)


def test_skeleton_loads_and_conforms(tmp_path: Path) -> None:
    target = _create(tmp_path, "xx-north", name="Example Land")
    assert sorted(p.name for p in target.iterdir()) == [
        "README.md",
        "__init__.py",
        "manifest.yaml",
        "pack.py",
    ]
    loaded = load_pack(target)
    assert loaded.manifest.id == "xx-north" and loaded.manifest.timezone == "Europe/Vienna"
    assert type(loaded.pack).__name__ == "ExampleLandPack"
    assert check_pack(loaded) == []
    # Empty, not invented: no rules, no holidays, no hints.
    assert loaded.pack.deadline_rules() == [] and loaded.pack.holidays(2026) == []
    with pytest.raises(KeyError):
        loaded.pack.compute_deadline("x", date(2026, 1, 5), DeadlineContext())
    assert "TODO" in (target / "pack.py").read_text("utf-8")


def test_nothing_is_overwritten(tmp_path: Path) -> None:
    target = _create(tmp_path)
    (target / "pack.py").write_text("# my work\n", "utf-8")
    with pytest.raises(ValueError, match="already exists"):
        _create(tmp_path)
    assert (target / "pack.py").read_text("utf-8") == "# my work\n"


@pytest.mark.parametrize(
    ("pack_id", "overrides", "message"),
    [
        ("XX", {}, "pack id"),
        ("../evil", {}, "pack id"),
        ("xx", {"country": "Xx"}, "country"),
        ("xx", {"language": "Deutsch"}, "language"),
        ("xx", {"timezone": "Mars/Base"}, "time zone"),
        ("xx", {"name": "a\nentrypoint: x:y"}, "one non-empty line"),
    ],
)
def test_bad_input_is_refused(
    tmp_path: Path, pack_id: str, overrides: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _create(tmp_path, pack_id, **overrides)
    assert list(tmp_path.iterdir()) == []


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = [
        "yy",
        "--name",
        "Ylandia",
        "--country",
        "YY",
        "--language",
        "yy",
        "--timezone",
        "UTC",
        "--packs-dir",
        str(tmp_path),
    ]
    assert scaffold.main(args) == 0
    assert "conformance" in capsys.readouterr().out
    assert scaffold.main(args) == 2
    assert "already exists" in capsys.readouterr().err


def test_class_names() -> None:
    assert scaffold.class_name("Deutschland") == "DeutschlandPack"
    assert scaffold.class_name("Côte d'Ivoire") == "CTeDIvoirePack"
    assert scaffold.class_name("1 Land") == "Pack1LandPack"
