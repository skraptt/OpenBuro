"""Türkiye: public holidays, half days and the court recess (adli tatil).

Fixed holidays follow 2429 sayılı Ulusal Bayram ve Genel Tatiller Hakkında Kanun.
Religious holidays move every year and come from data/religious_holidays.yaml.
The court recess (20 Temmuz – 31 Ağustos) follows HMK m. 102, CMK m. 331 and
İYUK m. 61.
"""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from core.packs.interface import Holiday, HolidayKind

DATA_FILE = Path(__file__).parent / "data" / "religious_holidays.yaml"

FIXED: list[tuple[int, int, str]] = [
    (1, 1, "Yılbaşı"),
    (4, 23, "Ulusal Egemenlik ve Çocuk Bayramı"),
    (5, 1, "Emek ve Dayanışma Günü"),
    (5, 19, "Atatürk'ü Anma, Gençlik ve Spor Bayramı"),
    (7, 15, "Demokrasi ve Millî Birlik Günü"),
    (8, 30, "Zafer Bayramı"),
    (10, 29, "Cumhuriyet Bayramı"),
]
FIXED_HALF_DAYS: list[tuple[int, int, str]] = [
    (10, 28, "Cumhuriyet Bayramı arifesi (öğleden sonra)"),
]
RELIGIOUS = {"ramazan": "Ramazan Bayramı", "kurban": "Kurban Bayramı"}


@lru_cache
def _religious_data(path: Path = DATA_FILE) -> dict[int, dict[str, Any]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    years = raw.get("years") or {}
    return {int(year): entry for year, entry in years.items()}


def religious_status(year: int, path: Path = DATA_FILE) -> str:
    """'missing', 'unverified' or 'verified' for the religious holidays of ``year``."""
    entry = _religious_data(path).get(year)
    if not entry:
        return "missing"
    return "verified" if entry.get("verified_by") else "unverified"


def religious_holidays(year: int, path: Path = DATA_FILE) -> list[Holiday]:
    entry = _religious_data(path).get(year) or {}
    result: list[Holiday] = []
    for key, name in RELIGIOUS.items():
        feast = entry.get(key) or {}
        if feast.get("arife"):
            result.append(
                Holiday(
                    name=f"{name} arifesi (öğleden sonra)",
                    start=feast["arife"],
                    end=feast["arife"],
                    kind=HolidayKind.HALF_DAY,
                )
            )
        days = sorted(feast.get("days") or [])
        if days:
            result.append(Holiday(name=name, start=days[0], end=days[-1], kind=HolidayKind.PUBLIC))
    return result


def holidays(year: int, path: Path = DATA_FILE) -> list[Holiday]:
    result = [
        Holiday(name=name, start=date(year, m, d), end=date(year, m, d), kind=HolidayKind.PUBLIC)
        for m, d, name in FIXED
    ]
    result += [
        Holiday(name=name, start=date(year, m, d), end=date(year, m, d), kind=HolidayKind.HALF_DAY)
        for m, d, name in FIXED_HALF_DAYS
    ]
    result += religious_holidays(year, path)
    result.append(
        Holiday(
            name="Adli tatil",
            start=date(year, 7, 20),
            end=date(year, 8, 31),
            kind=HolidayKind.COURT_RECESS,
        )
    )
    return sorted(result, key=lambda h: (h.start, h.kind.value))
