"""TR deadline rules. Expected dates are computed by hand from the cited articles.

Every case is synthetic. The dates below are the ones the engine must produce; a
lawyer should review this table when the rules change.
"""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.inbound.models import Channel, InboundStatus
from core.inbound.schemas import InboundItemRead
from core.packs.interface import DeadlineContext
from packs.tr import calendar as tr_calendar
from packs.tr.deadlines import RULES, compute, estimate_service_date, suggested_rules

NO_RECESS = DeadlineContext(court_recess_exempt=True)
DEFAULT = DeadlineContext()


@pytest.mark.parametrize(
    ("rule", "trigger", "context", "due"),
    [
        # Plain two weeks (HMK m. 92/2): Monday + 2 weeks = Monday.
        ("hmk.istinaf", date(2026, 12, 7), DEFAULT, date(2026, 12, 21)),
        # Ends on a Sunday → Monday (HMK m. 93).
        ("hmk.cevap", date(2026, 12, 6), DEFAULT, date(2026, 12, 21)),
        # Ends on 29 Ekim (Thursday) → Friday 30 Ekim.
        ("hmk.istinaf", date(2026, 10, 15), DEFAULT, date(2026, 10, 30)),
        # Ends in the court recess → one week after 31 Ağustos (HMK m. 104).
        ("hmk.istinaf", date(2026, 7, 10), DEFAULT, date(2026, 9, 7)),
        # ... unless the matter is not subject to the recess (HMK m. 103).
        ("hmk.istinaf", date(2026, 7, 10), NO_RECESS, date(2026, 7, 24)),
        # Ends on 31 Ağustos (last recess day) → 7 Eylül 2026 (Monday).
        ("hmk.bilirkisi_itiraz", date(2026, 8, 17), DEFAULT, date(2026, 9, 7)),
        # Ends on 1 Eylül: after the recess, no extension.
        ("hmk.temyiz", date(2026, 8, 18), DEFAULT, date(2026, 9, 1)),
        # 2027: ends 26.07 in the recess → 31.08.2027 (Tue) + 1 week = 07.09.2027 (Tue).
        ("hmk.istinaf", date(2027, 7, 12), DEFAULT, date(2027, 9, 7)),
        # CMK: three days after the recess (CMK m. 331/4).
        ("cmk.istinaf", date(2026, 7, 10), DEFAULT, date(2026, 9, 3)),
        ("cmk.temyiz", date(2026, 12, 7), DEFAULT, date(2026, 12, 21)),
        # İYUK: 30 days; in the recess → 7 days (earlier reading of İYUK m. 8/3).
        ("iyuk.istinaf", date(2026, 7, 15), DEFAULT, date(2026, 9, 7)),
        ("iyuk.temyiz", date(2026, 11, 2), DEFAULT, date(2026, 12, 2)),
        ("iyuk.dava_acma_idare", date(2026, 10, 1), DEFAULT, date(2026, 11, 30)),
        ("iyuk.dava_acma_vergi", date(2026, 10, 1), DEFAULT, date(2026, 10, 31)),
        # İİK: 7 days; not extended by the recess.
        ("iik.odeme_emrine_itiraz", date(2026, 7, 20), DEFAULT, date(2026, 7, 27)),
        # İİK: 1 Ocak is a holiday → next day, which is a Saturday (warned, not moved).
        ("iik.odeme_emrine_itiraz", date(2026, 12, 25), DEFAULT, date(2027, 1, 2)),
    ],
)
def test_due_dates(rule: str, trigger: date, context: DeadlineContext, due: date) -> None:
    result = compute(rule, trigger, context)
    assert result.due_date == due, result.steps
    assert result.trigger_date == trigger
    assert result.steps[-1].startswith("Son gün:")


def _warning(result_warnings: list[str], needle: str) -> bool:
    return any(needle in w for w in result_warnings)


def test_iyuk_extension_reports_both_readings() -> None:
    result = compute("iyuk.istinaf", date(2026, 7, 15), DEFAULT)
    assert _warning(result.warnings, "08.09.2026")


def test_saturday_is_warned_not_moved() -> None:
    result = compute("hmk.istinaf", date(2026, 12, 5), DEFAULT)
    assert result.due_date == date(2026, 12, 19)
    assert _warning(result.warnings, "Cumartesi")


def test_half_day_is_warned_not_moved() -> None:
    result = compute("hmk.istinaf", date(2026, 10, 14), DEFAULT)
    assert result.due_date == date(2026, 10, 28)
    assert _warning(result.warnings, "yarım gün")


def test_cmk_overlap_and_iik_recess_warnings() -> None:
    assert _warning(compute("cmk.istinaf", date(2026, 7, 10), DEFAULT).warnings, "işlemez")
    assert _warning(compute("iik.odeme_emrine_itiraz", date(2026, 7, 20), DEFAULT).warnings, "İİK")


def test_hmk_recess_reminds_about_exceptions() -> None:
    assert _warning(compute("hmk.istinaf", date(2026, 7, 10), DEFAULT).warnings, "m. 103")


def test_missing_religious_holidays_are_warned() -> None:
    result = compute("hmk.istinaf", date(2026, 12, 7), DEFAULT)
    assert _warning(result.warnings, "2026 yılı Ramazan/Kurban")


def test_unknown_rule() -> None:
    with pytest.raises(KeyError):
        compute("hmk.yok", date(2026, 1, 1), DEFAULT)


def test_every_rule_cites_an_article() -> None:
    for rule in RULES:
        assert " m. " in rule.legal_basis
        assert rule.params["law"] in {"hmk", "iik", "cmk", "iyuk"}


# --- Religious holidays from the data file (synthetic dates, not real ones) --------------

SYNTHETIC_YEAR = """
years:
  2031:
    source: "test"
    verified_by: null
    kurban:
      arife: 2031-03-10
      days: [2031-03-11, 2031-03-12, 2031-03-13, 2031-03-14]
  2032:
    source: "test"
    verified_by: "Av. Test, 2031-12-01"
    ramazan:
      arife: 2032-01-19
      days: [2032-01-20, 2032-01-21, 2032-01-22]
"""


@pytest.fixture
def data_file(tmp_path: Path) -> Path:
    path = tmp_path / "religious.yaml"
    path.write_text(SYNTHETIC_YEAR, encoding="utf-8")
    return path


def test_religious_holiday_moves_the_deadline(data_file: Path) -> None:
    # 2031-02-25 + 2 weeks = 2031-03-11, the first day of the (synthetic) feast.
    result = compute("hmk.istinaf", date(2031, 2, 25), DEFAULT, data_file)
    assert result.due_date == date(2031, 3, 15)
    assert any("Kurban Bayramı" in s for s in result.steps)
    assert _warning(result.warnings, "doğrulanmadı")


def test_religious_arife_is_a_half_day(data_file: Path) -> None:
    result = compute("hmk.istinaf", date(2032, 1, 5), DEFAULT, data_file)
    assert result.due_date == date(2032, 1, 19)
    assert _warning(result.warnings, "Ramazan Bayramı arifesi")
    assert not _warning(result.warnings, "2032 yılı")  # verified: no data warning


def test_religious_status(data_file: Path) -> None:
    assert tr_calendar.religious_status(2031, data_file) == "unverified"
    assert tr_calendar.religious_status(2032, data_file) == "verified"
    assert tr_calendar.religious_status(2033, data_file) == "missing"


def test_holiday_list_has_the_recess_and_fixed_days() -> None:
    days = tr_calendar.holidays(2027)
    names = {h.name for h in days}
    assert {"Yılbaşı", "Cumhuriyet Bayramı", "Adli tatil"} <= names
    recess = next(h for h in days if h.name == "Adli tatil")
    assert (recess.start, recess.end) == (date(2027, 7, 20), date(2027, 8, 31))


# --- Service date estimate and rule suggestions -----------------------------------------


def _item(channel: Channel, received_at: datetime) -> InboundItemRead:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    return InboundItemRead(
        id="00000000-0000-0000-0000-000000000001",
        channel=channel,
        source=None,
        external_id=None,
        sender=None,
        subject=None,
        received_at=received_at,
        body_text=None,
        attachments=[],
        classification=None,
        classification_confidence=None,
        matter_id=None,
        status=InboundStatus.NEW,
        created_at=now,
        updated_at=now,
    )


def test_e_tebligat_estimate_uses_turkish_local_date() -> None:
    # 22:30 UTC on 1 December is already 2 December in Türkiye (UTC+3).
    item = _item(Channel.EMAIL, datetime(2026, 12, 1, 22, 30, tzinfo=UTC))
    estimate = estimate_service_date(item)
    assert estimate is not None
    assert estimate.date == date(2026, 12, 7)
    assert "TAHMİNİDİR" in estimate.explanation and "UETS" in estimate.explanation


def test_no_estimate_for_uploads() -> None:
    assert estimate_service_date(_item(Channel.UPLOAD, datetime(2026, 12, 1, tzinfo=UTC))) is None


@pytest.mark.parametrize(
    ("document_type", "court", "rules"),
    [
        ("gerekceli_karar", "İstanbul 5. Asliye Hukuk Mahkemesi", ["hmk.istinaf"]),
        ("gerekceli_karar", "İstanbul Bölge Adliye Mahkemesi", ["hmk.temyiz"]),
        ("gerekceli_karar", "Ankara 3. Ağır Ceza Mahkemesi", ["cmk.istinaf"]),
        ("gerekceli_karar", "Ankara 2. İdare Mahkemesi", ["iyuk.istinaf"]),
        ("gerekceli_karar", "Ankara Bölge İdare Mahkemesi", ["iyuk.temyiz"]),
        ("dava_dilekcesi", "İzmir 2. Asliye Ticaret Mahkemesi", ["hmk.cevap"]),
        ("bilirkisi_raporu", "İzmir 2. Asliye Ticaret Mahkemesi", ["hmk.bilirkisi_itiraz"]),
        ("odeme_emri", "Ankara 12. İcra Dairesi", ["iik.odeme_emrine_itiraz"]),
        ("dava_dilekcesi", "Ankara 3. Ağır Ceza Mahkemesi", []),
        ("ara_karar", "İstanbul 5. Asliye Hukuk Mahkemesi", []),
        ("gerekceli_karar", None, []),
    ],
)
def test_suggested_rules(document_type: str, court: str | None, rules: list[str]) -> None:
    assert suggested_rules(document_type, court) == rules


def test_turkish_upper_case_court_names() -> None:
    assert suggested_rules("gerekceli_karar", "ANKARA 2. İDARE MAHKEMESİ") == ["iyuk.istinaf"]
    assert suggested_rules("gerekceli_karar", "İSTANBUL 3. AĞIR CEZA MAHKEMESİ") == ["cmk.istinaf"]


def test_court_names_without_turkish_letters() -> None:
    assert suggested_rules("gerekceli_karar", "ISTANBUL BOLGE ADLIYE MAHKEMESI") == ["hmk.temyiz"]
    assert suggested_rules("gerekceli_karar", "ANKARA BOLGE IDARE MAHKEMESI") == ["iyuk.temyiz"]
    assert suggested_rules("gerekceli_karar", "ANKARA 3. AGIR CEZA MAHKEMESI") == ["cmk.istinaf"]
