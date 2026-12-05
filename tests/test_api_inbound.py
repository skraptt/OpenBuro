from fastapi.testclient import TestClient

from tests.factories import make_inbound, make_matter


def test_create_inbound_item(api: TestClient, as_lawyer: dict[str, str]) -> None:
    item = make_inbound(api, as_lawyer, attachments=[{"filename": "ihtar.pdf", "size": 1024}])
    assert item["status"] == "new"
    assert item["attachments"][0]["filename"] == "ihtar.pdf"


def test_duplicate_external_id_conflicts(api: TestClient, as_lawyer: dict[str, str]) -> None:
    make_inbound(api, as_lawyer, external_id="<msg-1@example.test>")
    resp = api.post(
        "/inbound",
        json={
            "channel": "email",
            "source": "office-mailbox",
            "external_id": "<msg-1@example.test>",
            "received_at": "2026-12-01T10:00:00Z",
        },
        headers=as_lawyer,
    )
    assert resp.status_code == 409


def test_same_external_id_from_other_source_is_fine(
    api: TestClient, as_lawyer: dict[str, str]
) -> None:
    make_inbound(api, as_lawyer, external_id="42", source="a")
    make_inbound(api, as_lawyer, external_id="42", source="b")


def test_linking_to_matter_advances_status(api: TestClient, as_lawyer: dict[str, str]) -> None:
    item = make_inbound(api, as_lawyer)
    matter = make_matter(api, as_lawyer)
    resp = api.patch(
        f"/inbound/{item['id']}",
        json={"matter_id": matter["id"], "classification": "existing_matter"},
        headers=as_lawyer,
    )
    body = resp.json()
    assert body["status"] == "linked"
    assert body["classification"] == "existing_matter"
    assert [i["id"] for i in api.get("/inbound", params={"matter_id": matter["id"]}).json()] == [
        item["id"]
    ]


def test_link_to_unknown_matter(api: TestClient, as_lawyer: dict[str, str]) -> None:
    item = make_inbound(api, as_lawyer)
    resp = api.patch(
        f"/inbound/{item['id']}",
        json={"matter_id": "00000000-0000-0000-0000-000000000000"},
        headers=as_lawyer,
    )
    assert resp.status_code == 404


def test_confidence_must_be_a_probability(api: TestClient, as_lawyer: dict[str, str]) -> None:
    item = make_inbound(api, as_lawyer)
    resp = api.patch(
        f"/inbound/{item['id']}", json={"classification_confidence": 1.5}, headers=as_lawyer
    )
    assert resp.status_code == 422
