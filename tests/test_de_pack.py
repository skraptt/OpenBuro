"""Germany pack: holidays per Land, deadline counting, document hints, redaction.

Synthetic data only.
"""

from datetime import date

import pytest

from core.packs.interface import DeadlineComputation, DeadlineContext, HolidayKind
from packs.de import calendar as de_calendar
from packs.de import deadlines
from packs.de.classify import classify_text, find_court, find_file_numbers, normalize_file_number
from packs.de.pack import DeutschlandPack
from packs.de.redaction import PATTERNS, steuer_id_is_valid, sv_nummer_is_valid

pack = DeutschlandPack()


def _names(year: int, region: str | None) -> set[str]:
    return {h.name for h in pack.holidays(year, region)}


# --- Calendar -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("year", "easter"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2038, date(2038, 4, 25)),
    ],
)
def test_easter(year: int, easter: date) -> None:
    assert de_calendar.easter_sunday(year) == easter


def test_nationwide_holidays_2026() -> None:
    days = {h.start: h.name for h in pack.holidays(2026, "HH") if h.region is None}
    assert days == {
        date(2026, 1, 1): "Neujahr",
        date(2026, 4, 3): "Karfreitag",
        date(2026, 4, 6): "Ostermontag",
        date(2026, 5, 1): "Tag der Arbeit",
        date(2026, 5, 14): "Christi Himmelfahrt",
        date(2026, 5, 25): "Pfingstmontag",
        date(2026, 10, 3): "Tag der Deutschen Einheit",
        date(2026, 12, 25): "1. Weihnachtstag",
        date(2026, 12, 26): "2. Weihnachtstag",
    }


@pytest.mark.parametrize(
    ("land", "present", "absent"),
    [
        ("BY", {"Heilige Drei Könige", "Fronleichnam", "Allerheiligen"}, {"Reformationstag"}),
        ("NW", {"Fronleichnam", "Allerheiligen"}, {"Heilige Drei Könige"}),
        ("SN", {"Reformationstag", "Buß- und Bettag"}, {"Fronleichnam"}),
        ("BE", {"Internationaler Frauentag"}, {"Reformationstag", "Fronleichnam"}),
        ("MV", {"Internationaler Frauentag", "Reformationstag"}, {"Fronleichnam"}),
        ("TH", {"Weltkindertag", "Reformationstag"}, {"Fronleichnam"}),
        ("SL", {"Mariä Himmelfahrt", "Allerheiligen", "Fronleichnam"}, set()),
        ("HH", {"Reformationstag"}, {"Fronleichnam", "Allerheiligen"}),
        ("BB", {"Ostersonntag", "Pfingstsonntag", "Reformationstag"}, set()),
    ],
)
def test_land_holidays(land: str, present: set[str], absent: set[str]) -> None:
    names = _names(2026, land)
    assert present <= names
    assert not (absent & names)


def test_buss_und_bettag_is_a_wednesday() -> None:
    for year in range(2024, 2040):
        day = de_calendar.buss_und_bettag(year)
        assert day.weekday() == 2 and date(year, 11, 16) <= day <= date(year, 11, 22)


def test_no_court_recess_and_overview_without_region() -> None:
    holidays = pack.holidays(2026)
    assert all(h.kind is HolidayKind.PUBLIC for h in holidays)
    regional = [h for h in holidays if h.name == "Fronleichnam"]
    assert {h.region for h in regional} == {"BW", "BY", "HE", "NW", "RP", "SL"}


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("BY", "BY"),
        ("de-by", "BY"),
        ("Bayern", "BY"),
        ("NRW", "NW"),
        ("Thüringen", "TH"),
        ("Atlantis", None),
        (None, None),
        ("", None),
    ],
)
def test_region_names(value: str | None, code: str | None) -> None:
    assert de_calendar.normalize_region(value) == code


# --- Deadlines ----------------------------------------------------------------------


def _compute(rule: str, trigger: date, region: str | None = None) -> DeadlineComputation:
    return pack.compute_deadline(rule, trigger, DeadlineContext(region=region))


def test_every_rule_has_an_official_source() -> None:
    for rule in pack.deadline_rules():
        assert rule.source_url and rule.source_url.startswith("https://www.gesetze-im-internet.de/")
        assert rule.verified_by is None  # until a lawyer signs off


def test_month_end_and_weekend_are_explained() -> None:
    result = _compute("zpo.berufung", date(2026, 1, 31))
    assert result.due_date == date(2026, 3, 2)
    text = "\n".join(result.steps)
    assert "§ 188 Abs. 2, 3 BGB" in text and "Samstag" in text and "§ 222 Abs. 2 ZPO" in text
    assert any("fünf Monaten" in w for w in result.warnings)
    assert any("Notfrist" in w for w in result.warnings)
    assert any("Entwurf" in w for w in result.warnings)


def test_land_holiday_moves_the_deadline_only_there() -> None:
    assert _compute("stpo.einspruch_strafbefehl", date(2026, 5, 21), "BE").due_date == date(
        2026, 6, 4
    )
    by = _compute("stpo.einspruch_strafbefehl", date(2026, 5, 21), "BY")
    assert by.due_date == date(2026, 6, 5)
    assert any("Fronleichnam" in s and "§ 43 Abs. 2 StPO" in s for s in by.steps)


def test_without_region_the_earlier_date_and_a_warning() -> None:
    result = _compute("stpo.einspruch_strafbefehl", date(2026, 5, 21))
    assert result.due_date == date(2026, 6, 4)
    assert any("Kein Bundesland" in w for w in result.warnings)
    unknown = _compute("stpo.einspruch_strafbefehl", date(2026, 5, 21), "Atlantis")
    assert any("nicht erkannt" in w for w in unknown.warnings)


def test_partial_holiday_is_warned_not_counted() -> None:
    # 15.08.2028 is a Tuesday: Mariä Himmelfahrt in the Saarland, in Bavaria only locally.
    by = _compute("zpo.sofortige_beschwerde", date(2028, 8, 1), "BY")
    assert by.due_date == date(2028, 8, 15)
    assert any("Mariä Himmelfahrt" in w for w in by.warnings)
    assert _compute("zpo.sofortige_beschwerde", date(2028, 8, 1), "SL").due_date == date(
        2028, 8, 16
    )


def test_kschg_uses_bgb() -> None:
    result = _compute("kschg.klage", date(2027, 10, 11), "NW")
    assert result.due_date == date(2027, 11, 2)
    assert any("§ 193 BGB" in s for s in result.steps)


def test_rule_specific_warnings() -> None:
    assert any(
        "Vollstreckungsbescheid nicht verfügt" in w
        for w in _compute("zpo.widerspruch_mahnbescheid", date(2026, 4, 30)).warnings
    )
    assert any(
        "§ 58 Abs. 2 VwGO" in w
        for w in _compute("vwgo.anfechtungsklage", date(2026, 2, 28)).warnings
    )
    assert any(
        "§ 341 Abs. 2 StPO" in w for w in _compute("stpo.revision", date(2026, 5, 7)).warnings
    )


def test_unknown_rule() -> None:
    with pytest.raises(KeyError):
        _compute("zpo.nope", date(2026, 1, 1))


# --- Document hints -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Aktenzeichen: 2 O 123/26", {"az": "2 O 123/26"}),
        ("Az.: 12  C 4567 / 26", {"az": "12 C 4567/26"}),
        ("In Sachen ... VIII ZR 12/25", {"az": "VIII ZR 12/25"}),
        ("Geschäftsnummer: 3 Ca 1234/26", {"az": "3 Ca 1234/26"}),
        ("Ihr Zeichen 123 Js 456/26", {"az": "123 Js 456/26"}),
        ("Rechnung Nr. 2026/123 vom 12/2026", {}),
        ("am 12.03.2026 um 10 Uhr", {}),
    ],
)
def test_file_numbers(text: str, expected: dict[str, str]) -> None:
    assert find_file_numbers(text) == expected


def test_file_number_normalization_is_idempotent() -> None:
    once = normalize_file_number(" 2  O 123 / 26 ")
    assert once == "2 O 123/26" == normalize_file_number(once)


@pytest.mark.parametrize(
    ("text", "court"),
    [
        ("Amtsgericht Musterstadt\nAbteilung 12", "Amtsgericht Musterstadt"),
        ("Landgericht München I, 2. Zivilkammer", "Landgericht München I"),
        ("LANDGERICHT KÖLN", "Landgericht Köln"),
        ("Oberlandesgericht Frankfurt am Main", "Oberlandesgericht Frankfurt am Main"),
        ("vor dem LG Hamburg verhandelt", "Landgericht Hamburg"),
        ("Bundesgerichtshof", "Bundesgerichtshof"),
        ("ein Gericht hat entschieden", None),
    ],
)
def test_courts(text: str, court: str | None) -> None:
    assert find_court(text) == court


def test_default_judgment_is_an_official_notice() -> None:
    hints = classify_text(
        "Amtsgericht Musterstadt\nAz.: 4 C 321/26\nVersäumnisurteil\nIm Namen des Volkes"
    )
    assert hints.is_official_notice and hints.document_type == "versaeumnisurteil"
    assert deadlines.suggested_rules(hints.document_type, hints.court) == [
        "zpo.einspruch_versaeumnisurteil"
    ]


@pytest.mark.parametrize(
    ("court", "rules"),
    [
        ("Landgericht Musterstadt", ["zpo.berufung", "zpo.berufungsbegruendung"]),
        ("Oberlandesgericht Musterstadt", ["zpo.revision", "zpo.revisionsbegruendung"]),
        ("Arbeitsgericht Musterstadt", ["arbgg.berufung", "arbgg.berufungsbegruendung"]),
        ("Verwaltungsgericht Musterstadt", []),
    ],
)
def test_judgment_rules_depend_on_the_court(court: str, rules: list[str]) -> None:
    assert deadlines.suggested_rules("urteil", court) == rules


def test_ascii_umlauts_and_dismissal_letter() -> None:
    assert classify_text("VERSAEUMNISURTEIL").document_type == "versaeumnisurteil"
    letter = classify_text(
        "Sehr geehrte Frau Muster, hiermit kündigen wir das mit Ihnen bestehende"
        " Arbeitsverhältnis ordentlich zum 31.01.2027."
    )
    assert letter.document_type == "kuendigung" and not letter.is_official_notice


def test_ordinary_mail_is_not_an_official_notice() -> None:
    hints = classify_text("Hallo, können wir den Termin am Dienstag verschieben?")
    assert not hints.is_official_notice and hints.court is None


# --- Redaction ----------------------------------------------------------------------


def test_check_digits() -> None:
    assert steuer_id_is_valid("86 095 742 719")
    assert not steuer_id_is_valid("86 095 742 718")
    assert sv_nummer_is_valid("65 170839 J 003")
    assert not sv_nummer_is_valid("65 170839 J 004")


@pytest.mark.parametrize(
    ("kind", "text", "found"),
    [
        ("STEUERID", "Steuer-ID 86095742719.", "86095742719"),
        ("STEUERID", "Kundennummer 86095742718", None),
        ("SVNR", "SV-Nr. 65 170839 J 003", "65 170839 J 003"),
        ("PHONE", "Tel. 089 1234567 oder", "089 1234567"),
        ("PHONE", "mobil 0171/2345678", "0171/2345678"),
        ("PHONE", "Az. 2 O 123/26", None),
        ("PHONE", "am 01.02.2026", None),
    ],
)
def test_redaction_patterns(kind: str, text: str, found: str | None) -> None:
    pattern = next(p for p in PATTERNS if p.kind == kind)
    hits = [
        m.group(0)
        for m in pattern.pattern.finditer(text)
        if pattern.validate is None or pattern.validate(m.group(0))
    ]
    assert hits == ([found] if found else [])
