"""Turkish document conventions: file numbers, court names, document types.

Only patterns that are visible in the text itself. Facts about official senders
(e.g. e-Tebligat / KEP addresses) are added once verified, never guessed.
"""

import re

from core.packs.interface import ClassificationHints

_F = re.IGNORECASE | re.UNICODE

# PDF text extraction (and some mail clients) often lose Turkish letters:
# "GEREKÇELİ KARAR" arrives as "GEREKCELI KARAR". Word patterns accept both spellings.
# "i" too: Turkish lower-casing turns an ASCII "I" into "ı" ("IDARE" → "ıdare").
_ASCII_ALTERNATIVES = {
    "ç": "[çc]",
    "ğ": "[ğg]",
    "ı": "[ıi]",
    "i": "[iı]",
    "ö": "[öo]",
    "ş": "[şs]",
    "ü": "[üu]",
}


def loose(pattern: str) -> str:
    """Let every Turkish letter in a plain-word pattern also match its ASCII look-alike.

    Only for patterns made of words and simple escapes (no character classes).
    """
    return "".join(_ASCII_ALTERNATIVES.get(ch, ch) for ch in pattern)


_NUM = r"(\d{4})\s*/\s*(\d{1,7})"

# "Esas No: 2026/123", "E. 2026/123", "2026/123 Esas", "2026/123 E."
# "Karar No: 2026/45", "K. 2026/45", "2026/45 K."
# İcra: "Dosya No: 2026/1234", "2026/1234 Esas" also used by icra daireleri.
FILE_NUMBER_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "esas": [
        re.compile(r"\besas\s*(?:no|numaras[ıi])?\s*[:.]?\s*" + _NUM, _F),
        re.compile(r"(?<![\w.])E\.\s*(?:no\s*[:.]?\s*)?" + _NUM, re.UNICODE),
        re.compile(_NUM + r"\s*(?:esas\b|E\.)", _F),
    ],
    "karar": [
        re.compile(r"\bkarar\s*(?:no|numaras[ıi])\s*[:.]?\s*" + _NUM, _F),
        re.compile(r"(?<![\w.])K\.\s*(?:no\s*[:.]?\s*)?" + _NUM, re.UNICODE),
        re.compile(_NUM + r"\s*(?:karar\b|K\.)", _F),
    ],
    "dosya": [
        re.compile(r"\b(?:icra\s+)?dosya\s*(?:no|numaras[ıi])\s*[:.]?\s*" + _NUM, _F),
    ],
}

_COURT_TYPES = loose(
    r"asliye\s+hukuk|sulh\s+hukuk|asliye\s+ticaret|asliye\s+ceza|ağır\s+ceza|"
    r"iş|aile|tüketici|icra\s+hukuk|icra\s+ceza|kadastro|idare|vergi|"
    r"fikri\s+ve\s+sınai\s+haklar\s+hukuk|fikri\s+ve\s+sınai\s+haklar\s+ceza|çocuk"
)
_PLACE = r"(?:[A-ZÇĞİÖŞÜ][\wçğıöşüÇĞİÖŞÜ]+\s+){1,3}"
COURT_PATTERNS = [
    re.compile(
        _PLACE + r"(?:\d{1,3}\s*\.\s*)?(?:" + _COURT_TYPES + r")\s+mahkemesi", _F | re.UNICODE
    ),
    re.compile(_PLACE + r"(?:\d{1,3}\s*\.\s*)?" + loose(r"sulh\s+ceza\s+hakimliği"), _F),
    re.compile(_PLACE + r"(?:\d{1,3}\s*\.\s*)?icra\s+dairesi", _F),
    re.compile(_PLACE + loose(r"bölge\s+(?:adliye|idare)\s+mahkemesi"), _F),
    re.compile(loose(r"yargıtay\s+\d{1,2}\s*\.\s*(?:hukuk|ceza)\s+dairesi"), _F),
    re.compile(loose(r"danıştay\s+\d{1,2}\s*\.\s*dairesi"), _F),
]

# Most specific first.
DOCUMENT_TYPES: list[tuple[str, re.Pattern[str]]] = [
    ("odeme_emri", re.compile(loose(r"ödeme\s+emri"), _F)),
    ("icra_emri", re.compile(loose(r"icra\s+emri"), _F)),
    ("gerekceli_karar", re.compile(loose(r"gerekçeli\s+karar"), _F)),
    ("ara_karar", re.compile(loose(r"ara\s+karar"), _F)),
    ("durusma_davetiyesi", re.compile(loose(r"duruşma\s+(?:davetiyesi|günü|tarihi)"), _F)),
    ("bilirkisi_raporu", re.compile(loose(r"bilirkişi\s+rapor"), _F)),
    ("dava_dilekcesi", re.compile(loose(r"dava\s+dilekçe"), _F)),
    ("cevap_dilekcesi", re.compile(loose(r"cevap\s+dilekçe"), _F)),
    ("ihtarname", re.compile(r"ihtarname", _F)),
]
NOTICE_WORDS = re.compile(r"tebli[ğg]|e-?tebligat|uyap", _F)


def _normalize(year: str, number: str) -> str:
    return f"{int(year)}/{int(number)}"


_NUMBER_ONLY = re.compile(r"\s*" + _NUM + r"\s*")


def normalize_file_number(value: str) -> str:
    """'2026 / 0123' → '2026/123'. Other formats: case- and whitespace-insensitive."""
    match = _NUMBER_ONLY.fullmatch(value)
    if match:
        return _normalize(match.group(1), match.group(2))
    return re.sub(r"\s+", "", value).casefold()


def find_file_numbers(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for kind, patterns in FILE_NUMBER_PATTERNS.items():
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                found[kind] = _normalize(match.group(1), match.group(2))
                break
    return found


def find_court(text: str) -> str | None:
    best: re.Match[str] | None = None
    for pattern in COURT_PATTERNS:
        match = pattern.search(text)
        if match and (best is None or match.start() < best.start()):
            best = match
    return " ".join(best.group(0).split()) if best else None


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
