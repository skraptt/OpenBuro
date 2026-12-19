"""Deutschland: prozessuale Fristen und ihre Berechnung.

Status: ENTWURF. Die Regeln sind aus den zitierten Vorschriften erstellt, aber noch
nicht gegen den amtlichen Text auf gesetze-im-internet.de abgeglichen und noch von
keinem Rechtsanwalt geprüft (``verified_by`` leer). Jede Berechnung warnt deshalb.

Zählweise (in allen hier erfassten Verfahrensordnungen gleich):
- Der Tag des Ereignisses (Zustellung, Verkündung, Zugang) wird nicht mitgerechnet
  (§ 222 Abs. 1 ZPO i. V. m. § 187 Abs. 1 BGB; § 42 StPO).
- Wochen- und Monatsfristen enden mit dem Tag, der durch Benennung bzw. Zahl dem
  Ereignistag entspricht; fehlt dieser Tag im Monat, mit dem letzten Tag des Monats
  (§ 188 Abs. 2, 3 BGB; § 43 Abs. 1 StPO).
- Fällt das Ende auf einen Samstag, Sonntag oder allgemeinen Feiertag, endet die Frist
  mit Ablauf des nächsten Werktags (§ 222 Abs. 2 ZPO; § 193 BGB; § 43 Abs. 2 StPO).
  Maßgeblich sind die Feiertage am Ort des Gerichts: darum zählt das Bundesland
  (``context.region``). Ohne Land werden nur bundesweite Feiertage berücksichtigt,
  was die frühere Frist ergibt.
- Gerichtsferien gibt es nicht; ``court_recess_exempt`` spielt hier keine Rolle.
"""

from datetime import date, timedelta

from core.deadlines.calc import HolidayCalendar, add_period
from core.packs.interface import (
    DeadlineComputation,
    DeadlineContext,
    DeadlineExample,
    DeadlineRule,
    DurationUnit,
)

from . import calendar as de_calendar

PACK_ID = "de"
_W, _M = DurationUnit.WEEKS, DurationUnit.MONTHS
_GII = "https://www.gesetze-im-internet.de"

ZUSTELLUNG_URTEIL = "Zustellung des in vollständiger Form abgefassten Urteils"
FUENF_MONATE = (
    "Die Frist beginnt spätestens mit Ablauf von fünf Monaten nach der Verkündung"
    " ({basis}). Liegt die Verkündung länger zurück, ist die Frist früher abgelaufen:"
    " Verkündungsdatum prüfen."
)


def _rule(
    rule_id: str,
    title: str,
    basis: str,
    trigger: str,
    length: int,
    unit: DurationUnit,
    law: str,
    url: str,
    examples: list[DeadlineExample],
    **params: object,
) -> DeadlineRule:
    return DeadlineRule(
        id=rule_id,
        title=title,
        legal_basis=basis,
        trigger=trigger,
        length=length,
        unit=unit,
        params={"law": law, **params},
        source_url=f"{_GII}/{url}",
        examples=examples,
    )


def _ex(trigger: date, due: date, note: str = "", region: str | None = None) -> DeadlineExample:
    return DeadlineExample(trigger=trigger, due=due, note=note, region=region)


# Examples computed by hand from the cited provisions; recomputed by the conformance
# check. 2026: Ostern 5.4., Christi Himmelfahrt 14.5., Pfingstmontag 25.5.,
# Fronleichnam 4.6.
RULES: list[DeadlineRule] = [
    _rule(
        "zpo.berufung",
        "Berufung (Einlegung)",
        "§ 517 ZPO",
        ZUSTELLUNG_URTEIL,
        1,
        _M,
        "zpo",
        "zpo/__517.html",
        [
            _ex(date(2026, 3, 10), date(2026, 4, 10), "Fr"),
            _ex(date(2026, 3, 6), date(2026, 4, 7), "6.4. Ostermontag → Di"),
            _ex(date(2026, 1, 31), date(2026, 3, 2), "28.2. Sa → Mo (§ 188 Abs. 3 BGB)"),
        ],
        notfrist=True,
        five_months="§ 517 ZPO",
    ),
    _rule(
        "zpo.berufungsbegruendung",
        "Berufungsbegründung",
        "§ 520 Abs. 2 ZPO",
        ZUSTELLUNG_URTEIL,
        2,
        _M,
        "zpo",
        "zpo/__520.html",
        [
            _ex(date(2026, 4, 4), date(2026, 6, 4), "Do, kein Fronleichnam in HH", region="HH"),
            _ex(date(2026, 4, 4), date(2026, 6, 5), "Fronleichnam in NRW → Fr", region="NW"),
        ],
        five_months="§ 520 Abs. 2 Satz 1 ZPO",
        extendable=True,
    ),
    _rule(
        "zpo.revision",
        "Revision (Einlegung)",
        "§ 548 ZPO",
        ZUSTELLUNG_URTEIL,
        1,
        _M,
        "zpo",
        "zpo/__548.html",
        [_ex(date(2026, 10, 1), date(2026, 11, 2), "1.11. So → Mo")],
        notfrist=True,
        five_months="§ 548 ZPO",
    ),
    _rule(
        "zpo.revisionsbegruendung",
        "Revisionsbegründung",
        "§ 551 Abs. 2 ZPO",
        ZUSTELLUNG_URTEIL,
        2,
        _M,
        "zpo",
        "zpo/__551.html",
        [_ex(date(2026, 7, 31), date(2026, 9, 30), "kein 31.9. → 30.9. (§ 188 Abs. 3 BGB)")],
        five_months="§ 551 Abs. 2 Satz 3 ZPO",
        extendable=True,
    ),
    _rule(
        "zpo.einspruch_versaeumnisurteil",
        "Einspruch gegen Versäumnisurteil",
        "§ 339 Abs. 1 ZPO",
        "Zustellung des Versäumnisurteils",
        2,
        _W,
        "zpo",
        "zpo/__339.html",
        [_ex(date(2026, 12, 11), date(2026, 12, 28), "25./26.12. → Mo 28.12.")],
        notfrist=True,
    ),
    _rule(
        "zpo.einspruch_vollstreckungsbescheid",
        "Einspruch gegen Vollstreckungsbescheid",
        "§ 700 Abs. 1, § 339 Abs. 1 ZPO",
        "Zustellung des Vollstreckungsbescheids",
        2,
        _W,
        "zpo",
        "zpo/__700.html",
        [_ex(date(2026, 4, 23), date(2026, 5, 7))],
        notfrist=True,
    ),
    _rule(
        "zpo.widerspruch_mahnbescheid",
        "Widerspruch gegen Mahnbescheid",
        "§ 692 Abs. 1 Nr. 3, § 694 Abs. 1 ZPO",
        "Zustellung des Mahnbescheids",
        2,
        _W,
        "zpo",
        "zpo/__692.html",
        [_ex(date(2026, 4, 30), date(2026, 5, 15), "14.5. Christi Himmelfahrt → Fr")],
        late_still_possible=True,
    ),
    _rule(
        "zpo.sofortige_beschwerde",
        "Sofortige Beschwerde",
        "§ 569 Abs. 1 ZPO",
        "Zustellung der Entscheidung",
        2,
        _W,
        "zpo",
        "zpo/__569.html",
        [_ex(date(2026, 10, 17), date(2026, 11, 2), "31.10. Sa → Mo")],
        notfrist=True,
        five_months="§ 569 Abs. 1 Satz 2 ZPO",
    ),
    _rule(
        "zpo.verteidigungsanzeige",
        "Anzeige der Verteidigungsbereitschaft",
        "§ 276 Abs. 1 Satz 1 ZPO",
        "Zustellung der Klageschrift im schriftlichen Vorverfahren",
        2,
        _W,
        "zpo",
        "zpo/__276.html",
        [_ex(date(2026, 12, 18), date(2027, 1, 4), "1.1. Fr → Mo 4.1.")],
        notfrist=True,
    ),
    _rule(
        "arbgg.berufung",
        "Berufung (Arbeitsgericht)",
        "§ 66 Abs. 1 Satz 1 ArbGG",
        ZUSTELLUNG_URTEIL,
        1,
        _M,
        "arbgg",
        "arbgg/__66.html",
        [_ex(date(2026, 9, 30), date(2026, 10, 30), "Fr")],
        notfrist=True,
        five_months="§ 66 Abs. 1 Satz 2 ArbGG",
    ),
    _rule(
        "arbgg.berufungsbegruendung",
        "Berufungsbegründung (Arbeitsgericht)",
        "§ 66 Abs. 1 Satz 1 ArbGG",
        ZUSTELLUNG_URTEIL,
        2,
        _M,
        "arbgg",
        "arbgg/__66.html",
        [_ex(date(2026, 9, 1), date(2026, 11, 2), "1.11. So → Mo")],
        five_months="§ 66 Abs. 1 Satz 2 ArbGG",
        extendable=True,
    ),
    _rule(
        "kschg.klage",
        "Kündigungsschutzklage",
        "§ 4 Satz 1 KSchG",
        "Zugang der schriftlichen Kündigung",
        3,
        _W,
        "bgb",
        "kschg/__4.html",
        [
            _ex(date(2026, 10, 10), date(2026, 11, 2), "31.10. Sa → Mo"),
            _ex(date(2027, 10, 11), date(2027, 11, 1), "Mo", region="HH"),
            _ex(date(2027, 10, 11), date(2027, 11, 2), "Allerheiligen in NRW → Di", region="NW"),
        ],
    ),
    _rule(
        "stpo.berufung",
        "Berufung (Strafsachen)",
        "§ 314 Abs. 1 StPO",
        "Verkündung des Urteils",
        1,
        _W,
        "stpo",
        "stpo/__314.html",
        [_ex(date(2026, 12, 18), date(2026, 12, 28), "25.12. Fr → Mo 28.12.")],
        absent_from_service="§ 314 Abs. 2 StPO",
    ),
    _rule(
        "stpo.revision",
        "Revision (Strafsachen)",
        "§ 341 Abs. 1 StPO",
        "Verkündung des Urteils",
        1,
        _W,
        "stpo",
        "stpo/__341.html",
        [_ex(date(2026, 5, 7), date(2026, 5, 15), "14.5. Christi Himmelfahrt → Fr")],
        absent_from_service="§ 341 Abs. 2 StPO",
    ),
    _rule(
        "stpo.einspruch_strafbefehl",
        "Einspruch gegen Strafbefehl",
        "§ 410 Abs. 1 Satz 1 StPO",
        "Zustellung des Strafbefehls",
        2,
        _W,
        "stpo",
        "stpo/__410.html",
        [
            _ex(date(2026, 5, 21), date(2026, 6, 4), "Do", region="BE"),
            _ex(date(2026, 5, 21), date(2026, 6, 5), "Fronleichnam in BY → Fr", region="BY"),
        ],
    ),
    _rule(
        "vwgo.anfechtungsklage",
        "Anfechtungsklage",
        "§ 74 Abs. 1 Satz 1 VwGO",
        "Zustellung des Widerspruchsbescheids",
        1,
        _M,
        "vwgo",
        "vwgo/__74.html",
        [_ex(date(2026, 2, 28), date(2026, 3, 30), "28.3. Sa → Mo 30.3.")],
        instruction_check=True,
    ),
]
RULES_BY_ID = {r.id: r for r in RULES}

SHIFT_BASIS = {
    "zpo": "§ 222 Abs. 2 ZPO",
    "arbgg": "§ 222 Abs. 2 ZPO (über § 64 Abs. 6 ArbGG)",
    "vwgo": "§ 57 Abs. 2 VwGO i. V. m. § 222 Abs. 2 ZPO",
    "bgb": "§ 193 BGB",
    "stpo": "§ 43 Abs. 2 StPO",
}
START_BASIS = {
    "zpo": "§ 222 Abs. 1 ZPO i. V. m. § 187 Abs. 1 BGB",
    "arbgg": "§ 222 Abs. 1 ZPO i. V. m. § 187 Abs. 1 BGB",
    "vwgo": "§ 57 Abs. 2 VwGO, § 222 Abs. 1 ZPO i. V. m. § 187 Abs. 1 BGB",
    "bgb": "§ 187 Abs. 1 BGB",
    "stpo": "§ 42 StPO",
}
END_BASIS = {
    "zpo": "§ 188 Abs. 2, 3 BGB",
    "arbgg": "§ 188 Abs. 2, 3 BGB",
    "vwgo": "§ 188 Abs. 2, 3 BGB",
    "bgb": "§ 188 Abs. 2 BGB",
    "stpo": "§ 43 Abs. 1 StPO",
}
UNIT_DE = {
    DurationUnit.DAYS: ("Tag", "Tage"),
    DurationUnit.WEEKS: ("Woche", "Wochen"),
    DurationUnit.MONTHS: ("Monat", "Monate"),
}
WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def fmt(day: date) -> str:
    return f"{WEEKDAYS_DE[day.weekday()]}, {day:%d.%m.%Y}"


def _length(rule: DeadlineRule) -> str:
    one, many = UNIT_DE[rule.unit]
    return f"{rule.length} {one if rule.length == 1 else many}"


def compute(rule_id: str, trigger: date, context: DeadlineContext) -> DeadlineComputation:
    """Raises KeyError for an unknown rule."""
    rule = RULES_BY_ID[rule_id]
    law = str(rule.params["law"])
    land = de_calendar.normalize_region(context.region)
    steps = [
        f"Fristbeginn ({rule.trigger}): {fmt(trigger)}. Dieser Tag wird nicht"
        f" mitgerechnet ({START_BASIS[law]})."
    ]
    warnings = [
        "Entwurf: Diese Regel ist noch nicht gegen den amtlichen Gesetzestext abgeglichen"
        " und von keinem Rechtsanwalt geprüft. Frist selbst nachrechnen."
    ]

    end = add_period(trigger, rule.length, rule.unit)
    steps.append(f"{rule.legal_basis}: {_length(rule)} → {fmt(end)} ({END_BASIS[law]}).")

    years = range(trigger.year, end.year + 2)
    # Without a Land, holidays() lists every Land's: keep only the nationwide ones.
    cal = HolidayCalendar(
        h for y in years for h in de_calendar.holidays(y, land) if h.region in (None, land)
    )
    due = end
    while due.weekday() >= 5 or cal.holiday(due):
        reason = cal.holiday(due) or ("Samstag" if due.weekday() == 5 else "Sonntag")
        nxt = due + timedelta(days=1)
        steps.append(
            f"{fmt(due)} ist {reason}; die Frist endet mit Ablauf des nächsten Werktags"
            f" ({SHIFT_BASIS[law]}) → {fmt(nxt)}."
        )
        due = nxt

    if land is None:
        if context.region:
            warnings.append(
                f"Bundesland „{context.region}“ nicht erkannt: nur bundesweite Feiertage"
                " berücksichtigt."
            )
        else:
            warnings.append(
                "Kein Bundesland angegeben: nur bundesweite Feiertage berücksichtigt."
                " Landesfeiertage am Gerichtsort können die Frist verlängern."
            )
    else:
        steps.append(f"Feiertage: bundesweit und {de_calendar.LAENDER[land]}.")
        for day, name, laender in de_calendar.partial(due.year):
            if day == due and land in laender:
                warnings.append(
                    f"Am Fristende ({fmt(due)}) ist {name}. Gilt der Feiertag am"
                    " Gerichtsort, endet die Frist erst am nächsten Werktag. Hier wurde"
                    " die frühere Frist angenommen."
                )

    if rule.params.get("five_months"):
        warnings.append(FUENF_MONATE.format(basis=rule.params["five_months"]))
    if rule.params.get("extendable"):
        warnings.append(
            "Die Frist kann auf Antrag vor ihrem Ablauf verlängert werden. Eine bewilligte"
            " Verlängerung hier als neue Frist eintragen."
        )
    if rule.params.get("notfrist"):
        warnings.append(
            "Notfrist: nicht verlängerbar (§ 224 Abs. 1 ZPO). Bei Versäumung nur"
            " Wiedereinsetzung (§§ 233, 234 ZPO: zwei Wochen)."
        )
    if rule.params.get("late_still_possible"):
        warnings.append(
            "Keine Ausschlussfrist: Der Widerspruch ist zulässig, solange der"
            " Vollstreckungsbescheid nicht verfügt ist (§ 694 Abs. 1 ZPO). Trotzdem"
            " innerhalb der Frist einlegen."
        )
    if rule.params.get("absent_from_service"):
        warnings.append(
            "War der Angeklagte bei der Verkündung nicht anwesend, beginnt die Frist"
            f" mit der Zustellung ({rule.params['absent_from_service']})."
        )
    if rule.params.get("instruction_check"):
        warnings.append(
            "Nur bei ordnungsgemäßer Rechtsbehelfsbelehrung; sonst gilt grundsätzlich"
            " die Jahresfrist (§ 58 Abs. 2 VwGO). Die Monatsfrist ist die frühere."
        )

    steps.append(f"Fristende: {fmt(due)}, 24:00 Uhr.")
    return DeadlineComputation(
        pack_id=PACK_ID,
        rule_id=rule.id,
        rule_title=rule.title,
        legal_basis=rule.legal_basis,
        trigger_date=trigger,
        due_date=due,
        steps=steps,
        warnings=warnings,
    )


def suggested_rules(document_type: str | None, court: str | None) -> list[str]:
    """Which deadline probably starts with this kind of document."""
    court_l = (court or "").casefold()
    labour = "arbeitsgericht" in court_l
    administrative = "verwaltungsgericht" in court_l
    appellate = any(w in court_l for w in ("oberlandesgericht", "kammergericht", "landesarbeits"))
    by_type = {
        "versaeumnisurteil": ["zpo.einspruch_versaeumnisurteil"],
        "vollstreckungsbescheid": ["zpo.einspruch_vollstreckungsbescheid"],
        "mahnbescheid": ["zpo.widerspruch_mahnbescheid"],
        "strafbefehl": ["stpo.einspruch_strafbefehl"],
        "widerspruchsbescheid": ["vwgo.anfechtungsklage"],
        "kuendigung": ["kschg.klage"],
        "klageschrift": ["zpo.verteidigungsanzeige"],
    }
    if document_type in by_type:
        return by_type[document_type]
    if document_type == "urteil" and not administrative:
        if labour:
            return [] if appellate else ["arbgg.berufung", "arbgg.berufungsbegruendung"]
        if appellate:
            return ["zpo.revision", "zpo.revisionsbegruendung"]
        return ["zpo.berufung", "zpo.berufungsbegruendung"]
    return []
