import pytest

from packs.tr.classify import classify_text, find_court, find_file_numbers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Esas No: 2026/123", {"esas": "2026/123"}),
        ("ESAS NO : 2026 / 0123", {"esas": "2026/123"}),
        ("E. 2026/123 K. 2026/45", {"esas": "2026/123", "karar": "2026/45"}),
        ("Dosyanız 2026/123 Esas sayılıdır", {"esas": "2026/123"}),
        ("2026/77 E., 2026/8 K.", {"esas": "2026/77", "karar": "2026/8"}),
        ("Karar Numarası: 2026/45", {"karar": "2026/45"}),
        ("İcra Dosya No: 2026/1234", {"dosya": "2026/1234"}),
        ("Fatura 2026/5 tarihli", {}),
        ("tarih 15/12/2026", {}),
    ],
)
def test_file_numbers(text: str, expected: dict[str, str]) -> None:
    assert find_file_numbers(text) == expected


@pytest.mark.parametrize(
    ("text", "court"),
    [
        ("T.C. İstanbul 5. Asliye Hukuk Mahkemesi", "İstanbul 5. Asliye Hukuk Mahkemesi"),
        ("ANKARA 12. İCRA DAİRESİ", "ANKARA 12. İCRA DAİRESİ"),
        ("İstanbul Anadolu 3. İş Mahkemesi", "İstanbul Anadolu 3. İş Mahkemesi"),
        ("YARGITAY 3. HUKUK DAİRESİ", "YARGITAY 3. HUKUK DAİRESİ"),
        ("İzmir Bölge Adliye Mahkemesi", "İzmir Bölge Adliye Mahkemesi"),
        ("bir mahkeme kararı", None),
    ],
)
def test_courts(text: str, court: str | None) -> None:
    assert find_court(text) == court


def test_official_notice() -> None:
    hints = classify_text(
        "İstanbul 5. Asliye Hukuk Mahkemesi\nEsas No: 2026/123\nGerekçeli karar tebliğ edilmiştir."
    )
    assert hints.is_official_notice
    assert hints.document_type == "gerekceli_karar"
    assert hints.file_numbers == {"esas": "2026/123"}


def test_ordinary_mail_is_not_an_official_notice() -> None:
    hints = classify_text("Merhaba, kira sözleşmesi hakkında görüşmek istiyorum.")
    assert not hints.is_official_notice
    assert hints.court is None and hints.file_numbers == {}
