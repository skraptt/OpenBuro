"""Deutschland: gesetzliche Feiertage des Bundes und der Länder.

Feiertage sind Landesrecht (Feiertagsgesetze der Länder). Nur der Tag der Deutschen
Einheit ist bundesrechtlich festgelegt (Einigungsvertrag Art. 2 Abs. 2). Für den
Fristablauf zählen die Feiertage am Ort des Gerichts bzw. der Stelle, bei der die
Handlung vorzunehmen ist (§ 222 Abs. 2 ZPO, § 193 BGB). Deshalb hängt der
Kalender vom Land ab (``region``, z. B. "BY").

Es gibt keine Gerichtsferien mehr (abgeschafft 1997). § 227 Abs. 3 ZPO betrifft nur
Terminsverlegungen im Juli und August, nicht den Ablauf von Fristen. Darum enthält
dieser Kalender keinen COURT_RECESS.

Nur in einem Teil des Landes gelten (siehe ``PARTIAL``): Fronleichnam in einzelnen
Gemeinden Sachsens und Thüringens, Mariä Himmelfahrt in Bayern (Gemeinden mit
überwiegend katholischer Bevölkerung) und das Augsburger Friedensfest (nur Stadt
Augsburg). Sie werden NICHT als Feiertag gezählt, weil das die frühere Frist ergibt.
Die Fristberechnung warnt, wenn ein Fristende auf einen solchen Tag fällt.
"""

from datetime import date, timedelta

from core.packs.interface import Holiday, HolidayKind

LAENDER: dict[str, str] = {
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}
_ALIASES = {name.casefold(): code for code, name in LAENDER.items()} | {
    "nrw": "NW",
    "baden-wuerttemberg": "BW",
    "thueringen": "TH",
}


def normalize_region(region: str | None) -> str | None:
    """'DE-BY', 'by', 'Bayern' → 'BY'. Unknown values → None (only nationwide holidays)."""
    if not region:
        return None
    value = region.strip()
    if value.upper().startswith("DE-"):
        value = value[3:]
    if value.upper() in LAENDER:
        return value.upper()
    return _ALIASES.get(value.casefold())


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm / Meeus)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def buss_und_bettag(year: int) -> date:
    """Wednesday before 23 November (the last Sunday after Trinity is followed by it)."""
    day = date(year, 11, 22)
    return day - timedelta(days=(day.weekday() - 2) % 7)


def _national(year: int) -> list[tuple[date, str]]:
    easter = easter_sunday(year)
    return [
        (date(year, 1, 1), "Neujahr"),
        (easter - timedelta(days=2), "Karfreitag"),
        (easter + timedelta(days=1), "Ostermontag"),
        (date(year, 5, 1), "Tag der Arbeit"),
        (easter + timedelta(days=39), "Christi Himmelfahrt"),
        (easter + timedelta(days=50), "Pfingstmontag"),
        (date(year, 10, 3), "Tag der Deutschen Einheit"),
        (date(year, 12, 25), "1. Weihnachtstag"),
        (date(year, 12, 26), "2. Weihnachtstag"),
    ]


def _regional(year: int) -> list[tuple[date, str, frozenset[str]]]:
    easter = easter_sunday(year)
    rows: list[tuple[date, str, frozenset[str]]] = [
        (date(year, 1, 6), "Heilige Drei Könige", frozenset({"BW", "BY", "ST"})),
        (easter, "Ostersonntag", frozenset({"BB"})),
        (easter + timedelta(days=49), "Pfingstsonntag", frozenset({"BB"})),
        (
            easter + timedelta(days=60),
            "Fronleichnam",
            frozenset({"BW", "BY", "HE", "NW", "RP", "SL"}),
        ),
        (date(year, 8, 15), "Mariä Himmelfahrt", frozenset({"SL"})),
        (date(year, 11, 1), "Allerheiligen", frozenset({"BW", "BY", "NW", "RP", "SL"})),
        (buss_und_bettag(year), "Buß- und Bettag", frozenset({"SN"})),
    ]
    # Reformationstag: in the eastern Länder since 1990; HB, HH, NI and SH since 2018.
    reformation = {"BB", "MV", "SN", "ST", "TH"} | (
        {"HB", "HH", "NI", "SH"} if year >= 2018 else set()
    )
    rows.append((date(year, 10, 31), "Reformationstag", frozenset(reformation)))
    if year >= 2019:
        rows.append(
            (
                date(year, 3, 8),
                "Internationaler Frauentag",
                frozenset({"BE"} | ({"MV"} if year >= 2023 else set())),
            )
        )
        rows.append((date(year, 9, 20), "Weltkindertag", frozenset({"TH"})))
    return rows


def partial(year: int) -> list[tuple[date, str, frozenset[str]]]:
    """Holidays in only part of a Land: not counted, but warned about."""
    easter = easter_sunday(year)
    return [
        (
            easter + timedelta(days=60),
            "Fronleichnam (nur einzelne Gemeinden)",
            frozenset({"SN", "TH"}),
        ),
        (
            date(year, 8, 15),
            "Mariä Himmelfahrt (Gemeinden mit überwiegend katholischer Bevölkerung)",
            frozenset({"BY"}),
        ),
        (date(year, 8, 8), "Augsburger Friedensfest (nur Stadt Augsburg)", frozenset({"BY"})),
    ]


def holidays(year: int, region: str | None = None) -> list[Holiday]:
    """Nationwide holidays, plus the Land's own if ``region`` names one.

    Without a region, every Land's holidays are listed with ``region`` set, so an
    overview can show or filter them; a deadline is only ever computed for one Land.
    """
    land = normalize_region(region)
    result = [
        Holiday(name=name, start=day, end=day, kind=HolidayKind.PUBLIC)
        for day, name in _national(year)
    ]
    for day, name, laender in _regional(year):
        targets = sorted(laender) if land is None else ([land] if land in laender else [])
        result += [
            Holiday(name=name, start=day, end=day, kind=HolidayKind.PUBLIC, region=code)
            for code in targets
        ]
    return sorted(result, key=lambda h: (h.start, h.region or ""))
