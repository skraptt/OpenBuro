"""Web pages: matters and clients, administration (users, system status, audit log)."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.matters.models import Client, Matter
from core.users.models import User, UserRole
from tests.factories import make_client, make_matter


def _form(headers: dict[str, str], **fields: str) -> dict[str, str]:
    return {"csrf_token": headers["X-CSRF-Token"], **fields}


def _post(api: TestClient, url: str, headers: dict[str, str], **fields: str):  # type: ignore[no-untyped-def]
    return api.post(url, data=_form(headers, **fields), headers=headers, follow_redirects=False)


# --- Matters and clients -------------------------------------------------------------------


def test_json_api_paths_are_untouched(api: TestClient, as_staff: dict[str, str]) -> None:
    make_matter(api, as_staff)
    resp = api.get("/matters", headers=as_staff)
    assert resp.headers["content-type"].startswith("application/json")
    assert api.get("/clients", headers=as_staff).json()[0]["name"] == "Deneme Müvekkil"


def test_client_and_matter_from_the_web(
    api: TestClient, db: Session, as_staff: dict[str, str]
) -> None:
    resp = _post(api, "/office/clients/new", as_staff, kind="organization", name="Örnek <Ltd>")
    assert resp.status_code == 303
    client = db.scalars(select(Client)).one()
    assert resp.headers["location"] == f"/office/clients/{client.id}?done=client_created"
    assert "Örnek &lt;Ltd&gt;" in api.get(resp.headers["location"], headers=as_staff).text

    resp = _post(
        api,
        "/office/matters/new",
        as_staff,
        title="Kira alacağı",
        client_id=str(client.id),
        pack_id="tr",
        file_numbers="Esas: 2026/123\nkarar: 2026/45\n",
        court="İstanbul 3. Asliye Hukuk",
        court_recess_exempt="true",
    )
    assert resp.status_code == 303
    matter = db.scalars(select(Matter)).one()
    assert matter.file_numbers == {"esas": "2026/123", "karar": "2026/45"}
    assert matter.court_recess_exempt and matter.pack_id == "tr"
    page = api.get(f"/office/matters/{matter.id}", headers=as_staff).text
    assert "2026/123" in page and "Adli tatile tabi değil" in page

    listing = api.get("/office/matters?q=2026/123", headers=as_staff).text
    assert f"/office/matters/{matter.id}" in listing
    assert (
        f"/office/matters/{matter.id}"
        not in api.get("/office/matters?q=yok", headers=as_staff).text
    )
    assert (
        f"/office/matters/{matter.id}" in api.get("/office/matters?q=örnek", headers=as_staff).text
    )  # by client name
    partial = api.get("/office/matters?tab=all", headers=as_staff | {"HX-Request": "true"})
    assert "<html" not in partial.text and "Kira alacağı" in partial.text

    # Edit: close the matter; the audit log names the fields, not their values.
    resp = _post(
        api,
        f"/office/matters/{matter.id}/edit",
        as_staff,
        title="Kira alacağı",
        client_id=str(client.id),
        pack_id="tr",
        file_numbers="esas: 2026/123",
        status="closed",
    )
    assert resp.headers["location"] == f"/office/matters/{matter.id}?done=saved"
    db.refresh(matter)
    assert matter.status.value == "closed" and not matter.court_recess_exempt
    assert "Kira alacağı" not in api.get("/office/matters", headers=as_staff).text
    assert "Kira alacağı" in api.get("/office/matters?tab=closed", headers=as_staff).text
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "matter.update")).one()
    assert "2026/123" not in str(event.detail)


def test_matter_form_errors_keep_the_input(api: TestClient, as_staff: dict[str, str]) -> None:
    client = make_client(api, as_staff)
    resp = _post(
        api,
        "/office/matters/new",
        as_staff,
        title="Bir dosya",
        client_id=client["id"],
        file_numbers="esas 2026/1",
    )
    assert resp.status_code == 422
    assert "1. satırda" in resp.text and "Bir dosya" in resp.text
    assert (
        _post(api, "/office/matters/new", as_staff, title="X", client_id="nope").status_code == 422
    )
    resp = _post(
        api, "/office/matters/new", as_staff, title="X", client_id=client["id"], pack_id="zz"
    )
    assert resp.status_code == 422


def test_similar_client_names_are_shown_first(
    api: TestClient, db: Session, as_staff: dict[str, str]
) -> None:
    make_client(api, as_staff, name="Mehmet Yılmaz")
    resp = _post(api, "/office/clients/new", as_staff, kind="person", name="Mehmet Yılmaz")
    assert resp.status_code == 200 and "Benzer isimde" in resp.text
    assert db.scalar(select(Client).where(Client.name == "Mehmet Yılmaz").limit(2)) is not None
    assert len(list(db.scalars(select(Client)))) == 1
    resp = _post(
        api, "/office/clients/new", as_staff, kind="person", name="Mehmet Yılmaz", confirmed="true"
    )
    assert resp.status_code == 303
    assert len(list(db.scalars(select(Client)))) == 2


def test_client_edit_and_new_matter_link(api: TestClient, as_staff: dict[str, str]) -> None:
    client = make_client(api, as_staff)
    url = f"/office/clients/{client['id']}"
    assert f"/office/matters/new?client_id={client['id']}" in api.get(url, headers=as_staff).text
    form = api.get(f"/office/matters/new?client_id={client['id']}", headers=as_staff).text
    assert f'<option value="{client["id"]}" selected>' in form
    resp = _post(api, f"{url}/edit", as_staff, kind="person", name="Yeni Ad", phone="+90 555")
    assert resp.status_code == 303
    assert api.get(f"/clients/{client['id']}", headers=as_staff).json()["phone"] == "+90 555"


# --- Administration ------------------------------------------------------------------------


def test_admin_pages_are_for_admins_only(api: TestClient, as_lawyer: dict[str, str]) -> None:
    for url in ("/admin/users", "/admin/system", "/admin/audit"):
        resp = api.get(url, headers=as_lawyer)
        assert resp.status_code == 403 and "text/html" in resp.headers["content-type"]
    assert 'href="/admin/users"' not in api.get("/inbox", headers=as_lawyer).text


def test_admin_creates_and_manages_a_user(
    api: TestClient, db: Session, as_admin: dict[str, str], admin: User
) -> None:
    assert 'href="/admin/users"' in api.get("/inbox", headers=as_admin).text
    weak = _post(
        api, "/admin/users", as_admin, name="Yeni", email="y@example.test", initial_password="kisa"
    )
    assert weak.status_code == 422 and "Yeni" in weak.text

    resp = _post(
        api,
        "/admin/users",
        as_admin,
        name="Yeni Avukat",
        email="Yeni@Example.test",
        role="lawyer",
        initial_password="uzun ve güvenli bir cümle",
    )
    assert resp.status_code == 303
    user = db.scalars(select(User).where(User.email == "yeni@example.test")).one()
    assert user.must_change_password and user.role is UserRole.LAWYER
    again = _post(
        api, "/admin/users", as_admin, name="İkinci", email="yeni@example.test", role="staff"
    )
    assert again.status_code == 409

    url = f"/admin/users/{user.id}"
    page = api.get(url, headers=as_admin).text
    assert "user.create" in page  # its audit entries
    resp = _post(api, url, as_admin, name="Yeni Avukat", role="staff")  # is_active unticked
    assert resp.headers["location"] == f"{url}?done=saved"
    db.refresh(user)
    assert user.role.value == "staff" and not user.is_active

    resp = _post(api, f"{url}/password", as_admin, password="kisa")
    assert "error=auth.error.weak_password" in resp.headers["location"]
    resp = _post(api, f"{url}/password", as_admin, password="başka uzun bir geçici şifre")
    assert resp.headers["location"] == f"{url}?done=password_set"

    # The last admin cannot take away their own rights.
    own = f"/admin/users/{admin.id}"
    resp = _post(api, own, as_admin, name=admin.name, role="staff", is_active="true")
    assert "error=admin.error.last_admin" in resp.headers["location"]
    assert "Son aktif yönetici" in api.get(resp.headers["location"], headers=as_admin).text
    db.refresh(admin)
    assert admin.is_admin


def test_error_parameter_cannot_show_arbitrary_text(
    api: TestClient, as_admin: dict[str, str], admin: User
) -> None:
    page = api.get(f"/admin/users/{admin.id}?error=<script>x</script>", headers=as_admin).text
    assert "<script>x" not in page and "&lt;script&gt;" not in page


def test_system_status(api: TestClient, as_admin: dict[str, str]) -> None:
    page = api.get("/admin/system", headers=as_admin).text
    assert "Veritabanı şeması" in page and "Türkiye" in page
    assert re.search(r"0 / \d+", page)  # no TR rule is lawyer-verified yet
    assert "E-posta kutusu ayarlı değil" in page  # tests run without a mailbox
    assert "SECRET" not in page and "secret_key" not in page
    # The storage folder does not exist before the first file: that is fine.
    assert "Dosya deposuna yazılamıyor" not in page


def test_audit_log_page(
    api: TestClient, as_admin: dict[str, str], as_staff: dict[str, str]
) -> None:
    make_client(api, as_staff)
    page = api.get("/admin/audit", headers=as_admin).text
    assert "client.create" in page
    filtered = api.get("/admin/audit?entity_type=user", headers=as_admin).text
    assert "client.create" not in filtered
