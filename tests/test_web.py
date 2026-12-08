"""The HTML interface: login steps, inbox, item page, security headers."""

import re
from datetime import UTC, datetime

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.auth import crypto
from core.inbound.models import Channel, InboundItem, InboundStatus, LinkMethod
from core.storage import FileStorage
from core.users.models import User, UserRole
from tests.conftest import TEST_SECRET_KEY
from tests.pipeline_helpers import add_matter, receive

PASSWORD = "uzun-ve-guvenli-bir-parola"


def _csrf(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token in the page"
    return match.group(1)


def _form(headers: dict[str, str], **fields: str) -> dict[str, str]:
    return {"csrf_token": headers["X-CSRF-Token"], **fields}


# --- Login steps ---------------------------------------------------------------------------


def test_first_visit_goes_to_setup(api: TestClient) -> None:
    resp = api.get("/inbox", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/setup"
    page = api.get("/setup", headers={"Accept-Language": "de-DE,de;q=0.9"})
    assert "Ersteinrichtung" in page.text and 'lang="de"' in page.text


def test_setup_enrolment_and_inbox(api: TestClient, db: Session) -> None:
    form = {"name": "İlk Avukat", "email": "ilk@example.test", "password": PASSWORD}
    resp = api.post("/setup", data=form, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/enrol"
    assert api.get("/inbox", follow_redirects=False).headers["location"] == "/enrol"

    page = api.get("/enrol").text
    assert "<svg" in page
    secret = re.search(r'<code class="secret">([A-Z2-7]+)</code>', page)
    assert secret
    # A reload shows the same secret (the app on the phone keeps working).
    assert secret.group(1) in api.get("/enrol").text

    wrong = api.post("/enrol", data={"csrf_token": _csrf(page), "code": "12"})
    assert wrong.status_code in (401, 422)
    done = api.post(
        "/enrol",
        data={"csrf_token": _csrf(page), "code": pyotp.TOTP(secret.group(1)).now()},
    )
    assert done.status_code == 200
    assert len(re.findall(r"<li><code>[a-z0-9-]{14}</code></li>", done.text)) == 10
    inbox = api.get("/inbox")
    assert inbox.status_code == 200 and "Gelen kutusu" in inbox.text


def test_login_with_second_factor(api: TestClient, db: Session) -> None:
    secret = crypto.new_totp_secret()
    db.add(
        User(
            name="Deneme",
            email="deneme@example.test",
            role=UserRole.STAFF,
            password_hash=crypto.hash_password(PASSWORD),
            totp_secret_enc=crypto.SecretBox(TEST_SECRET_KEY).encrypt(secret),
            totp_enabled=True,
            language="en",
        )
    )
    db.flush()
    assert api.get("/inbox", follow_redirects=False).headers["location"] == "/login"
    bad = api.post("/login", data={"email": "deneme@example.test", "password": "yanlis-parola-1"})
    assert bad.status_code == 401 and "hatalı" in bad.text
    resp = api.post(
        "/login",
        data={"email": "deneme@example.test", "password": PASSWORD},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/2fa"
    page = api.get("/2fa").text
    wrong = api.post("/2fa", data={"csrf_token": _csrf(page), "code": "000000"})
    assert wrong.status_code == 401
    ok = api.post(
        "/2fa",
        data={"csrf_token": _csrf(page), "code": pyotp.TOTP(secret).now()},
        follow_redirects=False,
    )
    assert ok.headers["location"] == "/inbox"
    assert "Inbox" in api.get("/inbox").text  # the user's own language: English


def test_forms_need_the_csrf_token(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = api.post("/logout", headers={"Cookie": as_lawyer["Cookie"]})
    assert resp.status_code == 403
    assert api.get("/inbox", headers=as_lawyer).status_code == 200  # still logged in


def test_cross_site_posts_are_refused(api: TestClient) -> None:
    resp = api.post(
        "/login",
        data={"email": "x@example.test", "password": "y"},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403


def test_security_headers(api: TestClient) -> None:
    resp = api.get("/setup")
    csp = resp.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["cache-control"] == "no-store"
    assert '<script src="/static/vendor/htmx-2.0.4.min.js"' in resp.text
    assert api.get("/static/vendor/htmx-2.0.4.min.js").status_code == 200


def test_logout(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = api.post("/logout", data=_form(as_lawyer), headers=as_lawyer, follow_redirects=False)
    assert resp.headers["location"] == "/login"
    assert api.get("/inbox", headers=as_lawyer, follow_redirects=False).status_code == 303


def test_language_choice_is_remembered(
    api: TestClient, as_lawyer: dict[str, str], lawyer: User
) -> None:
    api.post(
        "/language", data=_form(as_lawyer, lang="de", back="//evil.example"), headers=as_lawyer
    )
    assert lawyer.language == "de"
    assert "Posteingang" in api.get("/inbox", headers=as_lawyer).text


# --- Inbox --------------------------------------------------------------------------------


def _item(db: Session, **values: object) -> InboundItem:
    item = InboundItem(
        channel=Channel.MANUAL,
        received_at=datetime(2026, 12, 2, 7, 30, tzinfo=UTC),
        attachments=[],
        references=[],
        extracted={},
        **values,
    )
    db.add(item)
    db.flush()
    return item


def test_inbox_lists_and_escapes(api: TestClient, db: Session, as_staff: dict[str, str]) -> None:
    _item(db, subject="<script>alert(1)</script>", sender="a@example.test")
    _item(db, subject="Arşivdeki", status=InboundStatus.ARCHIVED)
    page = api.get("/inbox", headers=as_staff).text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "Arşivdeki" not in page  # archived items are not in the "open" tab
    assert "02.12.2026 10:30" in page  # Europe/Istanbul
    archived = api.get("/inbox?tab=archived", headers=as_staff | {"HX-Request": "true"})
    assert "Arşivdeki" in archived.text and "<html" not in archived.text  # HTMX partial


def test_item_page_and_actions(
    api: TestClient, db: Session, storage: FileStorage, as_lawyer: dict[str, str], packs: object
) -> None:
    from core.inbound.pipeline import PipelineContext, process_item

    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    item = receive(db, storage, "tebligat.eml")
    process_item(db, item, PipelineContext(packs=packs))  # type: ignore[arg-type]
    page = api.get(f"/inbox/{item.id}", headers=as_lawyer).text
    assert "İstanbul 5. Asliye Hukuk Mahkemesi" in page
    assert matter.title in page and "Dosya numarası eşleşti" in page
    assert "karar-2026-123.pdf" in page
    assert "tahminidir" in page  # estimated service date of the proposed deadline

    # Undo the automatic link, then link by hand.
    form = _form(as_lawyer)
    api.post(f"/inbox/{item.id}/link/reject", data=form, headers=as_lawyer)
    assert item.matter_id is None
    resp = api.post(
        f"/inbox/{item.id}/link",
        data=form | {"matter_id": str(matter.id)},
        headers=as_lawyer,
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/inbox/{item.id}?done=linked"
    assert item.link_method is LinkMethod.USER
    api.post(f"/inbox/{item.id}/archive", data=form, headers=as_lawyer)
    assert item.status is InboundStatus.ARCHIVED
    api.post(f"/inbox/{item.id}/unarchive", data=form, headers=as_lawyer)
    db.refresh(item)
    assert item.status.value == "linked"
    api.post(f"/inbox/{item.id}/reprocess", data=form, headers=as_lawyer)
    assert item.processed_at is None


def test_unknown_item_is_an_html_page(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = api.get("/inbox/00000000-0000-0000-0000-000000000000", headers=as_lawyer)
    assert resp.status_code == 404
    assert "<html" in resp.text and "bulunamadı" in resp.text


def test_download_is_never_rendered(
    api: TestClient, db: Session, storage: FileStorage, as_lawyer: dict[str, str]
) -> None:
    item = receive(db, storage, "tebligat.eml")
    resp = api.get(f"/inbox/{item.id}/files/1", headers=as_lawyer)
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF-")
    assert resp.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in resp.headers["content-security-policy"]
    original = api.get(f"/inbox/{item.id}/files/0", headers=as_lawyer)
    assert original.headers["content-type"] == "application/octet-stream"
    assert api.get(f"/inbox/{item.id}/files/9", headers=as_lawyer).status_code == 404
    actions = list(db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == item.id)))
    assert actions.count("inbound.file_download") == 2


def test_must_change_password_first(
    api: TestClient, as_lawyer: dict[str, str], lawyer: User, db: Session
) -> None:
    lawyer.must_change_password = True
    db.flush()
    assert (
        api.get("/inbox", headers=as_lawyer, follow_redirects=False).headers["location"]
        == "/password"
    )
    assert api.get("/password", headers=as_lawyer).status_code == 200


def test_logged_in_pages_show_the_menu(
    api: TestClient, as_lawyer: dict[str, str], lawyer: User
) -> None:
    page = api.get("/inbox", headers=as_lawyer).text
    assert 'action="/logout"' in page and 'aria-current="page"' in page
    assert lawyer.name in page and "Avukat" in page
