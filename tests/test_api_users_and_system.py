from fastapi.testclient import TestClient

from core.api.deps import USER_HEADER
from core.users.models import User


def test_health(api: TestClient) -> None:
    assert api.get("/health").json() == {"status": "ok"}


def test_packs_endpoint_lists_tr(api: TestClient) -> None:
    packs = api.get("/packs").json()
    tr = next(p for p in packs if p["id"] == "tr")
    assert tr["country"] == "TR"
    assert "entrypoint" not in tr


def test_first_user_must_be_admin(api: TestClient) -> None:
    resp = api.post("/users", json={"name": "Ilk", "role": "lawyer"})
    assert resp.status_code == 422


def test_bootstrap_first_admin_without_header(api: TestClient) -> None:
    resp = api.post("/users", json={"name": "Ilk Yönetici", "role": "admin"})
    assert resp.status_code == 201
    events = api.get("/audit", params={"entity_type": "user"}).json()
    assert events[0]["actor_kind"] == "system"


def test_after_bootstrap_a_header_is_required(api: TestClient, admin: User) -> None:
    resp = api.post("/users", json={"name": "Yeni", "role": "staff"})
    assert resp.status_code == 401


def test_only_admin_adds_users(api: TestClient, lawyer: User, admin: User) -> None:
    body = {"name": "Yeni Personel", "role": "staff"}
    as_lawyer = {USER_HEADER: str(lawyer.id)}
    assert api.post("/users", json=body, headers=as_lawyer).status_code == 403
    resp = api.post("/users", json=body, headers={USER_HEADER: str(admin.id)})
    assert resp.status_code == 201


def test_duplicate_email_conflicts(api: TestClient, admin: User) -> None:
    body = {"name": "Kopya", "email": "admin@example.test", "role": "staff"}
    resp = api.post("/users", json=body, headers={USER_HEADER: str(admin.id)})
    assert resp.status_code == 409


def test_unknown_user_header(api: TestClient, admin: User) -> None:
    headers = {USER_HEADER: "00000000-0000-0000-0000-000000000000"}
    assert (
        api.post("/clients", json={"kind": "person", "name": "X"}, headers=headers).status_code
        == 401
    )
