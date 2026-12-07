"""Türkiye: procedural deadline rules and how they are counted.

Every rule cites its article; the text was checked against mevzuat.gov.tr
(metin tarihi 29.10.2026). The calculation explains itself step by step and, where
the law or the case law leaves room, returns the EARLIER date with a warning: the
lawyer decides, the system never silently picks the later reading.

Counting (same arithmetic in all four codes):
- HMK m. 92, İİK m. 19, CMK m. 39, İYUK m. 8: the day of service is not counted; weeks
  and months end on the corresponding day; a missing day of month → last day of month.
- Last day on an official holiday (HMK m. 93, İİK m. 19/3, CMK m. 39/4, İYUK m. 8/2):
  the period ends on the next day that is not a holiday.
- Court recess (20 Temmuz – 31 Ağustos), only if the period ENDS in it:
  HMK m. 104 → one week after the recess ends; İYUK m. 8/3 → seven days after the
  day following the end of the recess; CMK m. 331/4 → three days after the recess ends.
  İİK periods are not extended (no recess rule found in İİK).
"""

import re
from datetime import UTC, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from core.deadlines.calc import HolidayCalendar, add_period
from core.inbound.models import Channel
from core.inbound.schemas import InboundItemRead
from core.packs.interface import (
    DeadlineComputation,
    DeadlineContext,
    DeadlineExample,
    DeadlineRule,
    DurationUnit,
    ServiceDateEstimate,
)

from . import calendar as tr_calendar
from .classify import loose

PACK_ID = "tr"
TR_TZ = ZoneInfo("Europe/Istanbul")  # same as manifest.yaml
E_TEBLIGAT_DAYS = 5  # E-Tebligat Yönetmeliği m. 9/6

_W, _D = DurationUnit.WEEKS, DurationUnit.DAYS

RULES: list[DeadlineRule] = [
    DeadlineRule(
        id="hmk.cevap",
        title="Cevap dilekçesi",
        legal_basis="HMK m. 127",
        trigger="Dava dilekçesinin davalıya tebliği",
        length=2,
        unit=_W,
        params={"law": "hmk"},
    ),
    DeadlineRule(
        id="hmk.bilirkisi_itiraz",
        title="Bilirkişi raporuna itiraz",
        legal_basis="HMK m. 281",
        trigger="Bilirkişi raporunun tebliği",
        length=2,
        unit=_W,
        params={"law": "hmk"},
    ),
    DeadlineRule(
        id="hmk.istinaf",
        title="İstinaf başvurusu (hukuk)",
        legal_basis="HMK m. 345",
        trigger="İlamın tebliği",
        length=2,
        unit=_W,
        params={"law": "hmk"},
    ),
    DeadlineRule(
        id="hmk.temyiz",
        title="Temyiz başvurusu (hukuk)",
        legal_basis="HMK m. 361",
        trigger="Bölge adliye mahkemesi kararının tebliği",
        length=2,
        unit=_W,
        params={"law": "hmk"},
    ),
    DeadlineRule(
        id="iik.odeme_emrine_itiraz",
        title="Ödeme emrine itiraz",
        legal_basis="İİK m. 62",
        trigger="Ödeme emrinin tebliği",
        length=7,
        unit=_D,
        params={"law": "iik"},
    ),
    DeadlineRule(
        id="cmk.istinaf",
        title="İstinaf başvurusu (ceza)",
        legal_basis="CMK m. 273",
        trigger="Hükmün gerekçesiyle birlikte tebliği",
        length=2,
        unit=_W,
        params={"law": "cmk"},
    ),
    DeadlineRule(
        id="cmk.temyiz",
        title="Temyiz başvurusu (ceza)",
        legal_basis="CMK m. 291",
        trigger="Hükmün gerekçesiyle birlikte tebliği",
        length=2,
        unit=_W,
        params={"law": "cmk"},
    ),
    DeadlineRule(
        id="iyuk.dava_acma_idare",
        title="Dava açma (Danıştay / idare mahkemesi)",
        legal_basis="İYUK m. 7",
        trigger="İdari işlemin yazılı bildirimi",
        length=60,
        unit=_D,
        params={"law": "iyuk"},
    ),
    DeadlineRule(
        id="iyuk.dava_acma_vergi",
        title="Dava açma (vergi mahkemesi)",
        legal_basis="İYUK m. 7",
        trigger="Tebliğ veya tebliğ yerine geçen işlem",
        length=30,
        unit=_D,
        params={"law": "iyuk"},
    ),
    DeadlineRule(
        id="iyuk.istinaf",
        title="İstinaf başvurusu (idari yargı)",
        legal_basis="İYUK m. 45",
        trigger="İdare / vergi mahkemesi kararının tebliği",
        length=30,
        unit=_D,
        params={"law": "iyuk"},
    ),
    DeadlineRule(
        id="iyuk.temyiz",
        title="Temyiz başvurusu (Danıştay)",
        legal_basis="İYUK m. 46",
        trigger="Kararın tebliği",
        length=30,
        unit=_D,
        params={"law": "iyuk"},
    ),
]
SOURCES = {
    "hmk": "https://www.mevzuat.gov.tr/mevzuat?MevzuatNo=6100&MevzuatTur=1&MevzuatTertip=5",
    "iik": "https://www.mevzuat.gov.tr/mevzuat?MevzuatNo=2004&MevzuatTur=1&MevzuatTertip=3",
    "cmk": "https://www.mevzuat.gov.tr/mevzuat?MevzuatNo=5271&MevzuatTur=1&MevzuatTertip=5",
    "iyuk": "https://www.mevzuat.gov.tr/mevzuat?MevzuatNo=2577&MevzuatTur=1&MevzuatTertip=5",
}

# Hand-computed from the cited articles; recomputed by the pack conformance check.
# Not yet reviewed by a lawyer: verified_by stays empty until one signs off.
EXAMPLES: dict[str, list[DeadlineExample]] = {
    "hmk.cevap": [
        DeadlineExample(trigger=date(2026, 12, 6), due=date(2026, 12, 21), note="Pazar → Pzt")
    ],
    "hmk.bilirkisi_itiraz": [
        DeadlineExample(
            trigger=date(2026, 8, 17), due=date(2026, 9, 7), note="31.08'de biter → +1 hafta"
        )
    ],
    "hmk.istinaf": [
        DeadlineExample(trigger=date(2026, 7, 10), due=date(2026, 9, 7), note="adli tatil"),
        DeadlineExample(
            trigger=date(2026, 7, 10),
            due=date(2026, 7, 24),
            court_recess_exempt=True,
            note="HMK m. 103 işi",
        ),
        DeadlineExample(trigger=date(2026, 10, 15), due=date(2026, 10, 30), note="29 Ekim"),
    ],
    "hmk.temyiz": [
        DeadlineExample(trigger=date(2026, 8, 18), due=date(2026, 9, 1), note="tatilden sonra")
    ],
    "iik.odeme_emrine_itiraz": [
        DeadlineExample(trigger=date(2026, 7, 20), due=date(2026, 7, 27), note="uzama yok")
    ],
    "cmk.istinaf": [
        DeadlineExample(trigger=date(2026, 7, 10), due=date(2026, 9, 3), note="+3 gün")
    ],
    "cmk.temyiz": [DeadlineExample(trigger=date(2026, 12, 7), due=date(2026, 12, 21))],
    "iyuk.dava_acma_idare": [DeadlineExample(trigger=date(2026, 10, 1), due=date(2026, 11, 30))],
    "iyuk.dava_acma_vergi": [
        DeadlineExample(trigger=date(2026, 10, 1), due=date(2026, 10, 31), note="Cumartesi")
    ],
    "iyuk.istinaf": [
        DeadlineExample(trigger=date(2026, 7, 15), due=date(2026, 9, 7), note="+7 gün")
    ],
    "iyuk.temyiz": [DeadlineExample(trigger=date(2026, 11, 2), due=date(2026, 12, 2))],
}
RULES = [
    r.model_copy(update={"source_url": SOURCES[str(r.params["law"])], "examples": EXAMPLES[r.id]})
    for r in RULES
]
RULES_BY_ID = {r.id: r for r in RULES}

UNIT_TR = {DurationUnit.DAYS: "gün", DurationUnit.WEEKS: "hafta", DurationUnit.MONTHS: "ay"}
WEEKDAYS_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
HOLIDAY_SHIFT_BASIS = {
    "hmk": "HMK m. 93",
    "iik": "İİK m. 19/3",
    "cmk": "CMK m. 39/4",
    "iyuk": "İYUK m. 8/2",
}


def fmt(day: date) -> str:
    return f"{day:%d.%m.%Y} {WEEKDAYS_TR[day.weekday()]}"


def _calendar(years: range, data_file: Path) -> HolidayCalendar:
    return HolidayCalendar(h for y in years for h in tr_calendar.holidays(y, data_file))


def _recess_extension(
    law: str, due: date, recess_end: date, steps: list[str], warnings: list[str]
) -> date:
    if law == "hmk":
        extended = recess_end + timedelta(weeks=1)
        steps.append(
            f"Süre adli tatilde bitiyor; HMK m. 104 gereği adli tatilin bittiği"
            f" {fmt(recess_end)} gününden itibaren bir hafta uzar → {fmt(extended)}."
        )
        return extended
    if law == "iyuk":
        extended = recess_end + timedelta(days=7)
        steps.append(
            f"Süre çalışmaya ara verme döneminde bitiyor; İYUK m. 8/3 gereği yedi gün uzar"
            f" → {fmt(extended)}."
        )
        warnings.append(
            "İYUK m. 8/3 'ara vermenin sona erdiği günü izleyen tarihten itibaren yedi gün'"
            f" diyor: bu {fmt(extended)} ya da {fmt(extended + timedelta(days=1))} olarak"
            " okunabilir. Erken olan tarih gösterildi."
        )
        return extended
    if law == "cmk":
        extended = recess_end + timedelta(days=3)
        steps.append(
            f"Süre adli tatilde bitiyor; CMK m. 331/4 gereği adli tatilin bittiği günden"
            f" itibaren üç gün uzar → {fmt(extended)}."
        )
        return extended
    warnings.append(
        f"Süre adli tatil içinde ({fmt(due)}) bitiyor. İİK'da adli tatil uzaması"
        " bulunmadığı varsayıldı ve süre uzatılmadı; icra mahkemesi önündeki işlerde"
        " kontrol edin."
    )
    return due


def compute(
    rule_id: str,
    trigger: date,
    context: DeadlineContext,
    data_file: Path = tr_calendar.DATA_FILE,
) -> DeadlineComputation:
    """Raises KeyError for an unknown rule."""
    rule = RULES_BY_ID[rule_id]
    law = str(rule.params["law"])
    steps = [f"Başlangıç ({rule.trigger}): {fmt(trigger)}. Bu gün süreye sayılmaz."]
    warnings: list[str] = []

    due = add_period(trigger, rule.length, rule.unit)
    steps.append(f"{rule.legal_basis}: {rule.length} {UNIT_TR[rule.unit]} → {fmt(due)}.")

    years = range(trigger.year, due.year + 2)  # +1: a recess or holiday may push into it
    cal = _calendar(years, data_file)

    recess = cal.recess(due)
    if law == "cmk" and not context.court_recess_exempt:
        overlap = cal.overlapping_recess(trigger + timedelta(days=1), due)
        if overlap is not None:
            warnings.append(
                "CMK m. 331/4 'adli tatile rastlayan süreler işlemez' der; bu, sürenin tatil"
                " boyunca durduğu şeklinde de yorumlanabilir. Burada yalnızca tatilde biten"
                " süre uzatıldı (erken yorum). Tutuklu işlerde adli tatil uygulanmaz."
            )
    if recess is not None:
        if context.court_recess_exempt:
            steps.append(
                f"Süre adli tatilde bitiyor, ancak dosya adli tatile tabi olmayan iş olarak"
                f" işaretli: uzatılmadı (bkz. HMK m. 103). Son gün {fmt(due)}."
            )
        else:
            due = _recess_extension(law, due, recess.end, steps, warnings)
            if law == "hmk":
                warnings.append(
                    "HMK m. 103'teki işlerden biriyse (ör. ihtiyati tedbir, nafaka, işçi"
                    " davası, çekişmesiz yargı) adli tatil uzaması uygulanmaz: dosyayı"
                    " 'adli tatile tabi değil' olarak işaretleyin."
                )

    while True:
        name = cal.holiday(due)
        if name is None and due.weekday() != 6:
            break
        reason = name or "Pazar (hafta tatili)"
        nxt = due + timedelta(days=1)
        steps.append(
            f"{fmt(due)} tatil ({reason}); {HOLIDAY_SHIFT_BASIS[law]} gereği süre sonraki"
            f" güne geçer → {fmt(nxt)}."
        )
        due = nxt

    if due.weekday() == 5:
        warnings.append(
            f"Son gün Cumartesi ({fmt(due)}). Cumartesinin tatil sayılıp sürenin Pazartesiye"
            " uzayıp uzamadığı uygulamaya bağlıdır; erken tarih gösterildi, kontrol edin."
        )
    half = cal.half_day(due)
    if half:
        warnings.append(
            f"Son gün yarım gün tatil ({half}). Sürenin öğlene kadar mı biteceği yoksa"
            " uzayıp uzamadığı uygulamaya bağlıdır; erken tarih gösterildi, kontrol edin."
        )

    for year in range(trigger.year, due.year + 1):
        status = tr_calendar.religious_status(year, data_file)
        if status == "missing":
            warnings.append(
                f"{year} yılı Ramazan/Kurban Bayramı tarihleri sistemde yok: süre bir"
                " bayram gününe denk gelirse uzama hesaba katılmadı. Bayram tarihlerini"
                " kontrol edin."
            )
        elif status == "unverified":
            warnings.append(
                f"{year} yılı bayram tarihleri henüz bir avukat tarafından doğrulanmadı."
            )

    steps.append(f"Son gün: {fmt(due)}, mesai saati bitimine kadar.")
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


def estimate_service_date(item: InboundItemRead) -> ServiceDateEstimate | None:
    """Guess the date of service of a notice that arrived by e-mail.

    E-Tebligat Yönetmeliği m. 9/6: an electronic notification counts as served at the
    end of the fifth day after it reached the e-tebligat address. The notification
    e-mail is sent when it reaches the address (m. 10/2) but may arrive late (m. 10/3),
    so this is only an estimate that the lawyer must check against UETS.
    """
    if item.channel is not Channel.EMAIL:
        return None
    received = item.received_at
    if received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    arrived = received.astimezone(TR_TZ).date()
    served = arrived + timedelta(days=E_TEBLIGAT_DAYS)
    return ServiceDateEstimate(
        date=served,
        explanation=(
            f"Tebliğ tarihi TAHMİNİDİR: e-posta {fmt(arrived)} günü geldi; elektronik"
            f" tebligat ise adrese ulaştığı günü izleyen 5. günün sonunda yapılmış sayılır"
            f" (E-Tebligat Yön. m. 9/6) → {fmt(served)}. Bildirim e-postası gecikmiş"
            " olabilir ya da belge e-tebligatla gelmemiş olabilir: gerçek tebliğ tarihini"
            " UETS'den kontrol edip süreyi düzeltin."
        ),
    )


def tr_lower(text: str) -> str:
    """Turkish lower case: 'İ' → 'i', 'I' → 'ı' (str.lower would give 'i̇' and 'i')."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def suggested_rules(document_type: str | None, court: str | None) -> list[str]:
    """Which deadline probably starts with this kind of official document."""
    court_l = tr_lower(court or "")
    if document_type in ("odeme_emri", "icra_emri"):
        return ["iik.odeme_emrine_itiraz"] if document_type == "odeme_emri" else []
    if not court_l:
        return []
    criminal = re.search(r"\bceza\b", court_l) is not None
    administrative = re.search(loose(r"\b(?:idare|vergi|danıştay)\b"), court_l) is not None
    appellate = re.search(loose(r"\bbölge\b"), court_l) is not None
    if document_type == "gerekceli_karar":
        if administrative:
            return ["iyuk.temyiz"] if appellate else ["iyuk.istinaf"]
        if criminal:
            return ["cmk.temyiz"] if appellate else ["cmk.istinaf"]
        return ["hmk.temyiz"] if appellate else ["hmk.istinaf"]
    if criminal or administrative:
        return []
    if document_type == "dava_dilekcesi":
        return ["hmk.cevap"]
    if document_type == "bilirkisi_raporu":
        return ["hmk.bilirkisi_itiraz"]
    return []
