"""Interface translations (Türkçe, Deutsch, English) and locale-aware formatting.

Catalogs are flat JSON files in core/web/locales/<lang>.json: key → text, with
``{name}`` placeholders. A missing key falls back to English, then to the key itself,
and tests/test_web_i18n.py checks that every key used in a template exists in every
language. Texts produced by a jurisdiction pack (deadline steps and warnings) stay in
the pack's language: they quote the law.
"""

import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

LOCALES_DIR = Path(__file__).parent / "locales"
LANGUAGES: dict[str, str] = {"tr": "Türkçe", "de": "Deutsch", "en": "English"}
FALLBACK = "en"
Date = date  # inside Formatter the name "date" is the method below

MONTHS = {
    "tr": ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"],
    "de": ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}
MONTH_NAMES = {
    "tr": [
        "Ocak",
        "Şubat",
        "Mart",
        "Nisan",
        "Mayıs",
        "Haziran",
        "Temmuz",
        "Ağustos",
        "Eylül",
        "Ekim",
        "Kasım",
        "Aralık",
    ],
    "de": [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ],
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
}
WEEKDAYS = {
    "tr": ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"],
    "de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}


@lru_cache
def catalog(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((LOCALES_DIR / f"{lang}.json").read_text("utf-8"))
    return data


def translate(lang: str, key: str, **values: object) -> str:
    text = catalog(lang).get(key) or catalog(FALLBACK).get(key) or key
    return text.format(**values) if values else text


def negotiate(accept_language: str | None, default: str) -> str:
    """The first supported language in an Accept-Language header, else ``default``."""
    ranked: list[tuple[float, str]] = []
    for part in (accept_language or "").split(","):
        tag, _, params = part.strip().partition(";")
        quality = 1.0
        if params.strip().startswith("q="):
            try:
                quality = float(params.strip()[2:])
            except ValueError:
                quality = 0.0
        ranked.append((quality, tag.split("-")[0].lower()))
    for _, lang in sorted(ranked, key=lambda r: -r[0]):
        if lang in LANGUAGES:
            return lang
    return default


class Formatter:
    """Dates and times for one language and the firm's time zone."""

    def __init__(self, lang: str, tz: str) -> None:
        self.lang = lang
        self.tz = ZoneInfo(tz)

    def date(self, value: date | str | None, *, weekday: bool = False) -> str:
        """A date; also accepts an ISO string (as stored in JSON columns)."""
        if not value:
            return ""
        if isinstance(value, str):
            value = date.fromisoformat(value)
        if isinstance(value, datetime):
            value = value.astimezone(self.tz).date()
        if self.lang == "en":
            text = f"{value.day} {MONTHS['en'][value.month - 1]} {value.year}"
        else:
            text = f"{value:%d.%m.%Y}"
        if weekday:
            text = f"{WEEKDAYS[self.lang][value.weekday()]} {text}"
        return text

    def month(self, value: "Date") -> str:
        return f"{MONTH_NAMES[self.lang][value.month - 1]} {value.year}"

    def weekday(self, index: int) -> str:
        """Short name of a weekday, 0 = Monday."""
        return WEEKDAYS[self.lang][index]

    def datetime(self, value: datetime | None) -> str:
        if value is None:
            return ""
        local = value.astimezone(self.tz)
        return f"{self.date(local.date())} {local:%H:%M}"
