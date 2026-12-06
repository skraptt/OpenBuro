"""Regenerate the synthetic .eml fixtures: ``uv run python -m tests.fixtures.generate``.

Every name, number and address here is invented (CLAUDE.md §8). Domains use the
reserved ``.test`` TLD. The T.C. Kimlik No and IBAN are synthetic but have valid
check digits, so the redaction tests can recognize them.
"""

from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

from tests.pdfgen import build_pdf

OUT = Path(__file__).parent / "email"

SYNTHETIC_TCKN = "12345678950"


def synthetic_tr_iban() -> str:
    bban = "00061" + "0" + "0000000012345678"
    digits = "".join(str(int(c, 36)) for c in bban + "TR00")
    check = 98 - int(digits) % 97
    return f"TR{check:02d}{bban}"


def _base(sender: str, subject: str, msg_id: str, date: str) -> EmailMessage:
    msg = EmailMessage(policy=SMTP)
    msg["From"] = sender
    msg["To"] = "Örnek Hukuk Bürosu <buro@ornekhukuk.test>"
    msg["Subject"] = subject
    msg["Date"] = date
    msg["Message-ID"] = msg_id
    return msg


def new_client() -> bytes:
    iban = synthetic_tr_iban()
    msg = _base(
        "Zeynep Deneme <zeynep.deneme@posta.test>",
        "Kira sözleşmesi hakkında danışmak istiyorum",
        "<new-client-1@posta.test>",
        "Tue, 01 Dec 2026 09:15:00 +0300",
    )
    msg.set_content(
        "Merhaba,\n\n"
        "Ev sahibim kira sözleşmemi feshetmek istediğini söyledi ve 30 gün içinde "
        "evi boşaltmamı istiyor. Bu konuda sizden destek almak istiyorum.\n\n"
        f"T.C. Kimlik No: {SYNTHETIC_TCKN}\n"
        "Telefon: 0532 123 45 67\n"
        f"IBAN: {iban}\n\n"
        "Saygılarımla,\nZeynep Deneme\n"
    )
    return msg.as_bytes()


def tebligat() -> bytes:
    msg = _base(
        "e-Tebligat Bildirim <bildirim@tebligat.test>",
        "Elektronik tebligat: 2026/123 Esas",
        "<tebligat-2026-123@tebligat.test>",
        "Wed, 02 Dec 2026 10:00:00 +0300",
    )
    msg.set_content(
        "Sayın Av. Mehmet Örnek,\n\n"
        "Adınıza elektronik tebligat gönderilmiştir. Belge ektedir.\n"
        "İstanbul 5. Asliye Hukuk Mahkemesi, Esas No: 2026/123\n"
    )
    pdf = build_pdf(
        [
            "T.C.",
            "ISTANBUL 5. ASLIYE HUKUK MAHKEMESI",
            "Esas No: 2026/123",
            "GEREKCELI KARAR",
            "Davaci: Deneme Musteri  Davali: Ornek Karsi Taraf",
            "Isbu karar teblig tarihinden itibaren 2 hafta icinde istinaf yolu aciktir.",
        ]
    )
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename="karar-2026-123.pdf")
    return msg.as_bytes()


def scanned_pdf() -> bytes:
    msg = _base(
        "Deneme Müvekkil <muvekkil@posta.test>",
        "Taranmış belge",
        "<scan-1@posta.test>",
        "Wed, 02 Dec 2026 11:00:00 +0300",
    )
    msg.set_content("Ekte taranmış belgeyi gönderiyorum.\n")
    msg.add_attachment(build_pdf(None), maintype="application", subtype="pdf", filename="tara.pdf")
    return msg.as_bytes()


def reply() -> bytes:
    msg = _base(
        "Karşı Taraf Vekili <vekil@karsitaraf.test>",
        "Re: Elektronik tebligat: 2026/123 Esas",
        "<reply-1@karsitaraf.test>",
        "Thu, 03 Dec 2026 14:30:00 +0300",
    )
    msg["In-Reply-To"] = "<tebligat-2026-123@tebligat.test>"
    msg["References"] = "<older-0@tebligat.test> <tebligat-2026-123@tebligat.test>"
    msg.set_content("Sulh görüşmesi için müsait olduğunuz bir gün var mı?\n")
    return msg.as_bytes()


def spam() -> bytes:
    msg = _base(
        "Süper Kampanya <kampanya@reklam.test>",
        "Bu fırsatı kaçırmayın!!! %90 indirim",
        "<spam-1@reklam.test>",
        "Thu, 03 Dec 2026 03:00:00 +0000",
    )
    msg.set_content("Hemen tıklayın, kazanın! Bu e-postayı almak istemiyorsanız ...\n")
    return msg.as_bytes()


def html_only() -> bytes:
    msg = _base(
        "Bilgi <bilgi@sirket.test>",
        "Toplantı notları",
        "<html-1@sirket.test>",
        "Fri, 04 Dec 2026 08:00:00 +0300",
    )
    msg.set_content(
        "<html><head><style>p { color: red; }</style><title>Gizli başlık</title></head>"
        "<body><p>Toplantı &amp; görüşme</p><p>Ödeme tarihi: 15.12.2026</p>"
        "<script>alert('x')</script><div>Saygılarımızla</div></body></html>",
        subtype="html",
    )
    return msg.as_bytes()


def windows_1254() -> bytes:
    # Hand-written on purpose: 8bit body and an encoded subject in the Turkish codepage.
    body = (
        "Sayın avukat,\nŞirketimiz ödeme yapmadı; ihtarname göndermek istiyoruz.\nİyi çalışmalar.\n"
    )
    subject = "=?windows-1254?Q?=DDhtar_hakk=FDnda?="  # "İhtar hakkında"
    head = (
        "From: =?windows-1254?Q?=DEirket_M=FCd=FCr=FC?= <mudur@sirket.test>\r\n"
        "To: buro@ornekhukuk.test\r\n"
        f"Subject: {subject}\r\n"
        "Date: Fri, 04 Dec 2026 09:00:00 +0300\r\n"
        "Message-ID: <cp1254-1@sirket.test>\r\n"
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/plain; charset=windows-1254\r\n"
        "Content-Transfer-Encoding: 8bit\r\n\r\n"
    )
    return head.encode("ascii") + body.replace("\n", "\r\n").encode("cp1254")


def iso_8859_9() -> bytes:
    msg = _base(
        "Muhasebe <muhasebe@sirket.test>",
        "Fatura",
        "<latin5-1@sirket.test>",
        "Fri, 04 Dec 2026 09:30:00 +0300",
    )
    msg.set_content(
        "Ödenmemiş fatura: ğüşıöç İĞÜŞÖÇ\n", charset="iso-8859-9", cte="quoted-printable"
    )
    return msg.as_bytes()


FIXTURES = {
    "new_client.eml": new_client,
    "tebligat.eml": tebligat,
    "scanned_pdf.eml": scanned_pdf,
    "reply.eml": reply,
    "spam.eml": spam,
    "html_only.eml": html_only,
    "windows_1254.eml": windows_1254,
    "iso_8859_9.eml": iso_8859_9,
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, build in FIXTURES.items():
        (OUT / name).write_bytes(build())
        print("wrote", OUT / name)


if __name__ == "__main__":
    main()
