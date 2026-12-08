from fastapi.testclient import TestClient

from core.users.models import User


def test_health_is_public(api: TestClient) -> None:
    assert api.get("/health").json() == {"status": "ok"}


def test_everything_else_needs_a_login(api: TestClient) -> None:
    for path in ("/packs", "/inbound", "/matters", "/clients", "/tasks", "/deadlines", "/users"):
        assert api.get(path).status_code == 401, path


def test_packs_endpoint_lists_tr(api: TestClient, as_lawyer: dict[str, str]) -> None:
    packs = api.get("/packs", headers=as_lawyer).json()
    tr = next(p for p in packs if p["id"] == "tr")
    assert tr["country"] == "TR"
    assert "entrypoint" not in tr


def test_only_admin_adds_users(
    api: TestClient, as_lawyer: dict[str, str], as_admin: dict[str, str]
) -> None:
    body = {"name": "Yeni Personel", "role": "staff"}
    assert api.post("/users", json=body, headers=as_lawyer).status_code == 403
    resp = api.post("/users", json=body, headers=as_admin)
    assert resp.status_code == 201
    assert resp.json()["is_admin"] is False and resp.json()["totp_enabled"] is False


def test_duplicate_email_conflicts(api: TestClient, as_admin: dict[str, str]) -> None:
    body = {"name": "Kopya", "email": "ADMIN@example.test", "role": "staff"}
    assert api.post("/users", json=body, headers=as_admin).status_code == 409


def test_initial_password_must_be_strong(api: TestClient, as_admin: dict[str, str]) -> None:
    body = {"name": "Zayıf", "email": "weak@example.test", "initial_password": "kısa"}
    assert api.post("/users", json=body, headers=as_admin).status_code == 422
    body["initial_password"] = "uzun-ve-tek-seferlik-sifre"
    user = api.post("/users", json=body, headers=as_admin).json()
    assert user["must_change_password"] is True


def test_last_admin_cannot_be_removed(
    api: TestClient, as_admin: dict[str, str], admin: User
) -> None:
    resp = api.patch(f"/users/{admin.id}", json={"is_admin": False}, headers=as_admin)
    assert resp.status_code == 409
    resp = api.patch(f"/users/{admin.id}", json={"is_active": False}, headers=as_admin)
    assert resp.status_code == 409


def test_deactivated_user_is_logged_out(
    api: TestClient, as_admin: dict[str, str], as_lawyer: dict[str, str], lawyer: User
) -> None:
    assert api.get("/inbound", headers=as_lawyer).status_code == 200
    api.patch(f"/users/{lawyer.id}", json={"is_active": False}, headers=as_admin)
    assert api.get("/inbound", headers=as_lawyer).status_code == 401


def test_audit_log_is_for_lawyers_and_admins(
    api: TestClient, as_staff: dict[str, str], as_lawyer: dict[str, str]
) -> None:
    assert api.get("/audit", headers=as_staff).status_code == 403
    assert api.get("/audit", headers=as_lawyer).status_code == 200


def test_writes_need_the_csrf_token(api: TestClient, as_lawyer: dict[str, str]) -> None:
    body = {"kind": "person", "name": "CSRF Deneme"}
    cookie_only = {"Cookie": as_lawyer["Cookie"]}
    assert api.post("/clients", json=body, headers=cookie_only).status_code == 403
    wrong = cookie_only | {"X-CSRF-Token": "wrong"}
    assert api.post("/clients", json=body, headers=wrong).status_code == 403
    assert api.post("/clients", json=body, headers=as_lawyer).status_code == 201
