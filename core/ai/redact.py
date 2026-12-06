"""Pseudonymize text before it goes to a model, and restore the model's answer.

Each distinct value becomes a stable placeholder such as ``[EMAIL_1]``; the mapping
stays in memory for one request and is never stored or logged. The core knows only
country-neutral patterns (e-mail addresses, IBANs, international phone numbers,
names of the firm's clients). Packs add their own: national ID numbers, local phone
formats, ... (``JurisdictionPack.redaction_patterns``).
"""

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from core.packs.interface import RedactionPattern

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.UNICODE)
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
INTL_PHONE = re.compile(r"(?<![\w+])\+\d{1,3}(?:[ \-/.]?\(?\d{1,4}\)?){2,6}(?!\w)")
PLACEHOLDER = re.compile(r"\[([A-Z]+)_(\d+)\]")
MIN_NAME_LENGTH = 4  # shorter "names" would mostly hit ordinary words


def iban_is_valid(value: str) -> bool:
    """ISO 13616 mod-97 check."""
    compact = value.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


CORE_PATTERNS = (
    RedactionPattern("EMAIL", EMAIL),
    RedactionPattern("IBAN", IBAN, iban_is_valid),
    RedactionPattern("PHONE", INTL_PHONE),
)


class Redactor:
    def __init__(
        self,
        *,
        patterns: Iterable[RedactionPattern] = (),
        names: Iterable[str] = (),
    ) -> None:
        # Pack patterns first: they are more specific than the generic ones.
        self.patterns = [*patterns, *CORE_PATTERNS]
        unique = {n.strip() for n in names if len(n.strip()) >= MIN_NAME_LENGTH}
        # Longest first, so "Ayşe Yılmaz Kaya" wins over "Ayşe Yılmaz".
        self._names = [
            re.compile(r"(?<!\w)" + re.escape(n).replace(r"\ ", r"\s+") + r"(?!\w)", re.I)
            for n in sorted(unique, key=len, reverse=True)
        ]
        self._by_value: dict[tuple[str, str], str] = {}
        self._by_placeholder: dict[str, str] = {}
        self.counts: Counter[str] = Counter()

    @property
    def applied(self) -> bool:
        return bool(self.counts)

    def _placeholder(self, kind: str, value: str) -> str:
        if kind in ("NAME", "EMAIL"):
            key = (kind, " ".join(value.split()).casefold())
        else:
            key = (kind, value.replace(" ", ""))
        existing = self._by_value.get(key)
        if existing:
            return existing
        self.counts[kind] += 1
        placeholder = f"[{kind}_{self.counts[kind]}]"
        self._by_value[key] = placeholder
        self._by_placeholder[placeholder] = value
        return placeholder

    def redact(self, text: str) -> str:
        if not text:
            return text
        for rp in self.patterns:

            def repl(m: re.Match[str], rp: RedactionPattern = rp) -> str:
                value = m.group(0)
                if rp.validate is not None and not rp.validate(value):
                    return value
                return self._placeholder(rp.kind, value)

            text = rp.pattern.sub(repl, text)
        for name in self._names:
            text = name.sub(lambda m: self._placeholder("NAME", m.group(0)), text)
        return text

    def restore(self, text: str) -> str:
        return PLACEHOLDER.sub(lambda m: self._by_placeholder.get(m.group(0), m.group(0)), text)

    def restore_model[M: BaseModel](self, model: M) -> M:
        """Put the original values back into every string of a model's output."""
        return type(model).model_validate(self._restore_value(model.model_dump(mode="json")))

    def _restore_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.restore(value)
        if isinstance(value, list):
            return [self._restore_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self._restore_value(v) for k, v in value.items()}
        return value
