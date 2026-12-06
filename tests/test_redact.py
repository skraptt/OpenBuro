import pytest
from pydantic import BaseModel

from core.ai.redact import Redactor, iban_is_valid
from packs.tr.redaction import PATTERNS as TR_PATTERNS
from packs.tr.redaction import tckn_is_valid
from tests.fixtures.generate import SYNTHETIC_TCKN, synthetic_tr_iban


def tr_redactor(names: list[str] | None = None) -> Redactor:
    return Redactor(patterns=TR_PATTERNS, names=names or [])


def test_tckn_check_digits() -> None:
    assert tckn_is_valid(SYNTHETIC_TCKN)
    assert not tckn_is_valid("12345678951")  # wrong last digit
    assert not tckn_is_valid("02345678950")  # cannot start with 0


def test_valid_tckn_is_replaced_invalid_is_kept() -> None:
    r = tr_redactor()
    out = r.redact(f"TCKN {SYNTHETIC_TCKN}, sipariş no 12345678951")
    assert SYNTHETIC_TCKN not in out
    assert "[TCKN_1]" in out
    assert "12345678951" in out


def test_iban() -> None:
    iban = synthetic_tr_iban()
    assert iban_is_valid(iban)
    spaced = " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))
    out = tr_redactor().redact(f"IBAN: {spaced} ve {iban}")
    assert out == "IBAN: [IBAN_1] ve [IBAN_1]"  # same account, spaced or not
    broken = iban[:-1] + ("0" if iban[-1] != "0" else "1")
    assert broken in tr_redactor().redact(broken)


@pytest.mark.parametrize(
    "phone",
    ["0532 123 45 67", "05321234567", "+90 532 123 45 67", "(212) 555 12 34", "0 216 444-55-66"],
)
def test_turkish_phone_numbers(phone: str) -> None:
    out = tr_redactor().redact(f"Tel: {phone}.")
    assert "[PHONE_1]" in out
    assert not any(ch.isdigit() for ch in out.replace("[PHONE_1]", ""))


def test_international_phone_and_email() -> None:
    r = Redactor()
    out = r.redact("Call +49 30 1234 5678 or write to Ayse.Test@Example.test")
    assert out == "Call [PHONE_1] or write to [EMAIL_1]"


def test_file_numbers_and_dates_are_left_alone() -> None:
    text = "Esas No: 2026/123, Karar No: 2026/45, tarih 15.12.2026, 2 hafta"
    assert tr_redactor().redact(text) == text


def test_names_case_insensitive_and_consistent() -> None:
    r = tr_redactor(["Zeynep Deneme", "Ali"])  # "Ali" is too short to redact safely
    out = r.redact("Zeynep Deneme yazdı. ZEYNEP  DENEME tekrar yazdı. Ali de.")
    assert out == "[NAME_1] yazdı. [NAME_1] tekrar yazdı. Ali de."
    assert r.counts == {"NAME": 1}


def test_restore_round_trip() -> None:
    class Out(BaseModel):
        summary: str
        items: list[str]

    r = tr_redactor(["Zeynep Deneme"])
    redacted = r.redact(f"Zeynep Deneme, TCKN {SYNTHETIC_TCKN}")
    assert "Zeynep" not in redacted
    restored = r.restore_model(Out(summary=f"Müvekkil: {redacted}", items=["[NAME_1]", "[X_9]"]))
    assert restored.summary == f"Müvekkil: Zeynep Deneme, TCKN {SYNTHETIC_TCKN}"
    assert restored.items == ["Zeynep Deneme", "[X_9]"]  # unknown placeholders stay as they are


def test_nothing_found() -> None:
    r = tr_redactor()
    assert r.redact("Merhaba") == "Merhaba"
    assert not r.applied
