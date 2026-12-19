"""German personal data patterns, replaced before text is sent to a model.

The core already covers e-mail addresses, IBANs, international (+49) phone numbers
and client names.
"""

import re

from core.packs.interface import RedactionPattern

# Steuerliche Identifikationsnummer: 11 digits, often written 2-3-3-3.
STEUER_ID = re.compile(r"(?<!\d)[1-9]\d(?:\s?\d{3}){3}(?!\d)")
# Sozialversicherungsnummer: area (2), birth date DDMMYY (6), initial letter, serial (2),
# check digit; often written with spaces: "12 150780 M 123".
SV_NUMMER = re.compile(r"(?<![\w])\d{2}\s?\d{6}\s?[A-Z]\s?\d{3}(?![\w])")
# National numbers: trunk 0, area code, subscriber number, with the usual separators.
PHONE = re.compile(r"(?<![\d+/])\(?0[1-9]\d{1,4}\)?(?:[\s/\-]?\d{2,5}){1,4}(?![\d/])")


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def steuer_id_is_valid(value: str) -> bool:
    """Check digit after ISO 7064 MOD 11,10, as the Bundeszentralamt für Steuern uses."""
    digits = _digits(value)
    if len(digits) != 11 or digits[0] == "0":
        return False
    product = 10
    for ch in digits[:10]:
        total = (int(ch) + product) % 10 or 10
        product = (total * 2) % 11
    check = 11 - product
    return (0 if check == 10 else check) == int(digits[10])


def sv_nummer_is_valid(value: str) -> bool:
    """Check digit of a Sozialversicherungsnummer (letter as its alphabet position)."""
    compact = value.replace(" ", "")
    if len(compact) != 12 or not compact[8].isalpha():
        return False
    letter = f"{ord(compact[8].upper()) - ord('A') + 1:02d}"
    digits = compact[:8] + letter + compact[9:11]
    weights = [2, 1, 2, 5, 7, 1, 2, 1, 2, 1, 2, 1]
    total = sum(sum(divmod(int(d) * w, 10)) for d, w in zip(digits, weights, strict=True))
    return total % 10 == int(compact[11])


def phone_is_plausible(value: str) -> bool:
    return 7 <= len(_digits(value)) <= 13


PATTERNS = [
    RedactionPattern("STEUERID", STEUER_ID, steuer_id_is_valid),
    RedactionPattern("SVNR", SV_NUMMER, sv_nummer_is_valid),
    RedactionPattern("PHONE", PHONE, phone_is_plausible),
]
