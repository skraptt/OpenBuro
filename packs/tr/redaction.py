"""Turkish personal data patterns, replaced before text is sent to a model."""

import re

from core.packs.interface import RedactionPattern

TCKN = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")
# Mobile (5xx) and landline (2xx-4xx) numbers, with or without +90 / 0 and separators.
PHONE = re.compile(
    r"(?<![\d+])(?:\+90[\s\-]?|0090[\s\-]?|0[\s\-]?)?"  # country / trunk prefix
    r"\(?[2-5]\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
)


def tckn_is_valid(value: str) -> bool:
    """T.C. Kimlik No check digits (10th and 11th)."""
    if len(value) != 11 or not value.isdigit() or value[0] == "0":
        return False
    d = [int(c) for c in value]
    tenth = ((d[0] + d[2] + d[4] + d[6] + d[8]) * 7 - (d[1] + d[3] + d[5] + d[7])) % 10
    eleventh = sum(d[:10]) % 10
    return d[9] == tenth and d[10] == eleventh


PATTERNS = [
    RedactionPattern("TCKN", TCKN, tckn_is_valid),
    RedactionPattern("PHONE", PHONE),
]
