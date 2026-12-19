"""German document conventions: Aktenzeichen, court names, document types.

Only patterns visible in the text itself. Facts about senders (e.g. beA / EGVP
addresses of courts) are added once verified, never guessed.
"""

import re

from core.packs.interface import ClassificationHints

_F = re.IGNORECASE | re.UNICODE

# PDF text extraction and plain-text mail often spell umlauts as "ae", "oe", "ue", "ss"
# or drop the dots ("Versaumnisurteil"). Word patterns accept all three spellings.
_ASCII_ALTERNATIVES = {
    "ä": "(?:ä|ae|a)",
    "ö": "(?:ö|oe|o)",
    "ü": "(?:ü|ue|u)",
    "ß": "(?:ß|ss)",
}


def loose(pattern: str) -> str:
    """Let every umlaut in a plain-word pattern also match its ASCII spellings."""
    return "".join(_ASCII_ALTERNATIVES.get(ch, ch) for ch in pattern)


# Registerzeichen of the courts and public prosecutors that small firms meet most.
# Civil: C (AG), O / OH (LG), S / T (LG appeals), U / W (OLG), ZR / ZB (BGH),
# F / UF / WF (family); labour: Ca, Sa, Ta, AZR; administrative: K, L, A, B;
# criminal: Js (StA), Ds, Cs, Ls, KLs, Ns, Ss, Ws, Qs, StR; insolvency: IN, IK; enforcement: M.
REGISTERS = (
    "AZR|ZR|ZB|StR|KLs|OH|UF|WF|IN|IK|Ca|Sa|Ta|Js|Ds|Cs|Ls|Ns|Ss|Ws|Qs|C|O|S|T|U|W|F|K|L|A|B|M"
)
_CHAMBER = r"(?:[IVX]{1,6}|\d{1,4})"
_AZ = (
    r"(?<![\w/])(" + _CHAMBER + r"\s+(?:" + REGISTERS + r")\s+\d{1,6}\s*/\s*(?:\d{2}|\d{4}))"
    r"(?![\w/])"
)
_LABEL = r"(?:Az\.?|Aktenzeichen|Gesch(?:ä|ae)ftsnummer|Gesch(?:ä|ae)ftszeichen|Gz\.?)\s*:?\s*"
AZ_LABELLED = re.compile(_LABEL + _AZ, re.UNICODE)
AZ_BARE = re.compile(_AZ, re.UNICODE)

_PLACE = (
    r"(?:[A-ZÄÖÜ][\wäöüß\-]+(?:\s+(?:am|an\s+der|in\s+der|im)\s+[A-ZÄÖÜ][\wäöüß\-]+)?"
    r"(?:\s+I{1,3}\b)?)"  # "Landgericht München I"
)
_COURTS = (
    r"Oberlandesgericht|Landesarbeitsgericht|Oberverwaltungsgericht|Landessozialgericht|"
    r"Verwaltungsgerichtshof|Landgericht|Amtsgericht|Arbeitsgericht|Verwaltungsgericht|"
    r"Sozialgericht|Finanzgericht|Staatsanwaltschaft"
)
_ABBREVIATIONS = {
    "AG": "Amtsgericht",
    "LG": "Landgericht",
    "OLG": "Oberlandesgericht",
    "ArbG": "Arbeitsgericht",
    "LAG": "Landesarbeitsgericht",
    "VG": "Verwaltungsgericht",
    "OVG": "Oberverwaltungsgericht",
    "SG": "Sozialgericht",
    "LSG": "Landessozialgericht",
    "StA": "Staatsanwaltschaft",
}
COURT_PATTERNS = [
    re.compile(r"\b(" + _COURTS + r")\s+(" + _PLACE + r")", re.UNICODE),
    # Letterheads in capitals: "LANDGERICHT KÖLN".
    re.compile(r"\b(" + _COURTS.upper() + r")\s+([A-ZÄÖÜ][A-ZÄÖÜ\-]+(?:\s+I{1,3}\b)?)", re.UNICODE),
    re.compile(r"\b(" + "|".join(_ABBREVIATIONS) + r")\s+(" + _PLACE + r")", re.UNICODE),
    re.compile(
        r"\b(Kammergericht|Bundesgerichtshof|Bundesarbeitsgericht|Bundesverwaltungsgericht|"
        r"Bundessozialgericht|Bundesfinanzhof)\b()",
        re.UNICODE,
    ),
]
_NOT_A_PLACE = {"Az", "Aktenzeichen", "Geschäftsnummer", "Urteil", "Beschluss", "Im", "In", "Der"}

# Most specific first: a Vollstreckungsbescheid mentions the Mahnbescheid, a
# Versäumnisurteil is an Urteil, and so on.
DOCUMENT_TYPES: list[tuple[str, re.Pattern[str]]] = [
    ("versaeumnisurteil", re.compile(loose(r"versäumnisurteil"), _F)),
    ("vollstreckungsbescheid", re.compile(r"vollstreckungsbescheid", _F)),
    ("mahnbescheid", re.compile(r"mahnbescheid", _F)),
    ("strafbefehl", re.compile(r"strafbefehl", _F)),
    ("widerspruchsbescheid", re.compile(r"widerspruchsbescheid", _F)),
    ("urteil", re.compile(r"\burteil\b|im\s+namen\s+des\s+volkes", _F)),
    ("beschluss", re.compile(r"\bbeschlu(?:ss|ß)\b", _F)),
    ("ladung", re.compile(loose(r"\bladung\b|termin\s+zur\s+mündlichen\s+verhandlung"), _F)),
    (
        "klageschrift",
        re.compile(r"\bklageschrift\b|\b(?:erhebe|erheben)\s+(?:ich|wir)\s+klage", _F),
    ),
    (
        "kuendigung",
        re.compile(
            loose(r"kündigung\s+des\s+arbeitsverhältnisses|kündigen\s+(?:wir|ich)\s+")
            + loose(r"(?:das|ihr)\s+(?:mit\s+ihnen\s+bestehende\s+)?arbeitsverhältnis"),
            _F,
        ),
    ),
]
NOTICE_WORDS = re.compile(
    r"zustellung|zugestellt|empfangsbekenntnis|\bbeA\b|elektronisches\s+anwaltspostfach", _F
)


def normalize_file_number(value: str) -> str:
    """'2  O 123 / 26' → '2 O 123/26'. Idempotent; case is kept (Js ≠ JS is not an issue)."""
    return re.sub(r"\s*/\s*", "/", " ".join(value.split()))


def find_file_numbers(text: str) -> dict[str, str]:
    match = AZ_LABELLED.search(text) or AZ_BARE.search(text)
    return {"az": normalize_file_number(match.group(1))} if match else {}


def _title(place: str) -> str:
    """'FRANKFURT-HÖCHST II' → 'Frankfurt-Höchst II' (Roman numerals stay)."""
    words = place.split()
    return " ".join(
        w if set(w) <= {"I"} else "-".join(p.capitalize() for p in w.split("-")) for w in words
    )


def find_court(text: str) -> str | None:
    best: tuple[int, str] | None = None
    for pattern in COURT_PATTERNS:
        for match in pattern.finditer(text):
            kind, place = match.group(1), match.group(2)
            if place in _NOT_A_PLACE:
                continue
            kind = _ABBREVIATIONS.get(kind, kind)
            if kind.isupper():
                kind, place = kind.capitalize(), _title(place)
            name = " ".join(f"{kind} {place}".split())
            if best is None or match.start() < best[0]:
                best = (match.start(), name)
            break
    return best[1] if best else None


def find_document_type(text: str) -> str | None:
    for name, pattern in DOCUMENT_TYPES:
        if pattern.search(text):
            return name
    return None


def classify_text(text: str) -> ClassificationHints:
    court = find_court(text)
    file_numbers = find_file_numbers(text)
    document_type = find_document_type(text)
    official = court is not None and (
        bool(NOTICE_WORDS.search(text)) or document_type is not None or bool(file_numbers)
    )
    return ClassificationHints(
        document_type=document_type,
        is_official_notice=official,
        court=court,
        file_numbers=file_numbers,
    )
