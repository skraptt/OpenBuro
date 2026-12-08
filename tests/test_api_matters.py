from fastapi.testclient import TestClient

from tests.factories import make_client, make_matter


def test_create_and_read_matter(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer)
    assert matter["status"] == "open"
    assert matter["file_numbers"] == {"esas": "2026/123"}
    assert api.get(f"/matters/{matter['id']}", headers=as_lawyer).json()["title"] == matter["title"]


def test_mutations_require_user(api: TestClient) -> None:
    assert api.post("/clients", json={"kind": "person", "name": "X"}).status_code == 401


def test_matter_for_unknown_client(api: TestClient, as_lawyer: dict[str, str]) -> None:
    body = {"client_id": "00000000-0000-0000-0000-000000000000", "title": "X"}
    assert api.post("/matters", json=body, headers=as_lawyer).status_code == 404


def test_patch_matter_and_audit_lists_fields_not_values(
    api: TestClient, as_lawyer: dict[str, str]
) -> None:
    matter = make_matter(api, as_lawyer)
    resp = api.patch(
        f"/matters/{matter['id']}",
        json={"status": "closed", "notes": "gizli not"},
        headers=as_lawyer,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "closed"
    events = api.get("/audit", params={"entity_id": matter["id"]}, headers=as_lawyer).json()
    update = next(e for e in events if e["action"] == "matter.update")
    assert update["detail"] == {"fields": ["notes", "status"]}
    assert "gizli not" not in str(events)


def test_patch_cannot_null_required_field(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer)
    resp = api.patch(f"/matters/{matter['id']}", json={"title": None}, headers=as_lawyer)
    assert resp.status_code == 422


def test_patch_can_clear_optional_field(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer, reference="BÜRO-1")
    resp = api.patch(f"/matters/{matter['id']}", json={"reference": None}, headers=as_lawyer)
    assert resp.json()["reference"] is None


def test_list_matters_by_client(api: TestClient, as_lawyer: dict[str, str]) -> None:
    client = make_client(api, as_lawyer)
    make_matter(api, as_lawyer, client_id=client["id"])
    make_matter(api, as_lawyer)
    listed = api.get("/matters", params={"client_id": client["id"]}, headers=as_lawyer).json()
    assert [m["client_id"] for m in listed] == [client["id"]]


def test_client_search_treats_wildcards_literally(
    api: TestClient, as_lawyer: dict[str, str]
) -> None:
    make_client(api, as_lawyer, name="Yüzde %100 A.Ş.", kind="organization")
    make_client(api, as_lawyer, name="Başka Şirket", kind="organization")
    assert [
        c["name"] for c in api.get("/clients", params={"q": "%"}, headers=as_lawyer).json()
    ] == ["Yüzde %100 A.Ş."]


def test_pagination_bounds(api: TestClient, as_lawyer: dict[str, str]) -> None:
    assert api.get("/clients", params={"limit": 500}, headers=as_lawyer).status_code == 422
