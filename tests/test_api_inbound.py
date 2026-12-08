import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.inbound.ingest import ingest_email
from core.inbound.models import Channel, InboundItem, InboundStatus, LinkMethod
from core.storage import FileStorage
from tests.conftest import load_eml
from tests.factories import make_inbound, make_matter
from tests.pdfgen import build_pdf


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
    assert [
        i["id"]
        for i in api.get("/inbound", params={"matter_id": matter["id"]}, headers=as_lawyer).json()
    ] == [item["id"]]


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


# --- M2: upload, reprocess, link decisions -------------------------------------------------


def _upload(api: TestClient, headers: dict[str, str], name: str, data: bytes, ctype: str) -> Any:
    return api.post("/inbound/upload", files={"file": (name, data, ctype)}, headers=headers)


def test_upload_eml(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = _upload(api, as_lawyer, "tebligat.eml", load_eml("tebligat.eml"), "message/rfc822")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["channel"] == "upload" and body["source"] == "upload"
    assert body["message_id"] == "<tebligat-2026-123@tebligat.test>"
    assert body["processed_at"] is None  # the worker picks it up
    assert [a["filename"] for a in body["attachments"]] == ["original.eml", "karar-2026-123.pdf"]
    again = _upload(api, as_lawyer, "tebligat.eml", load_eml("tebligat.eml"), "message/rfc822")
    assert again.status_code == 409


def test_upload_pdf(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = _upload(
        api, as_lawyer, "../karar.pdf", build_pdf(["Esas No: 2026/5"]), "application/pdf"
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["subject"] == "karar.pdf"
    assert "2026/5" in body["attachment_text"]


def test_upload_rejects_other_types(api: TestClient, as_lawyer: dict[str, str]) -> None:
    assert _upload(api, as_lawyer, "a.png", b"\x89PNG", "image/png").status_code == 415
    # The declared type and the name do not make a file a PDF: its content does.
    assert _upload(api, as_lawyer, "fake.pdf", b"\x89PNG", "application/pdf").status_code == 415
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00"
    assert _upload(api, as_lawyer, "fake.eml", png, "message/rfc822").status_code == 415
    assert _upload(api, as_lawyer, "a.pdf", b"", "application/pdf").status_code == 415


def test_upload_needs_a_user(api: TestClient) -> None:
    assert _upload(api, {}, "a.pdf", build_pdf(["x"]), "application/pdf").status_code == 401


def test_reprocess(api: TestClient, as_lawyer: dict[str, str], db: Session) -> None:
    item = make_inbound(api, as_lawyer)
    row = db.get(InboundItem, uuid.UUID(item["id"]))
    assert row is not None
    row.status, row.attempts, row.last_error = InboundStatus.FAILED, 5, "AIError: x"
    row.processed_at = None
    db.flush()
    resp = api.post(f"/inbound/{item['id']}/reprocess", headers=as_lawyer)
    body = resp.json()
    assert (body["status"], body["attempts"], body["last_error"]) == ("new", 0, None)


def test_confirm_suggested_link(api: TestClient, as_lawyer: dict[str, str], db: Session) -> None:
    matter = make_matter(api, as_lawyer)
    item = make_inbound(api, as_lawyer)
    assert api.post(f"/inbound/{item['id']}/link/confirm", headers=as_lawyer).status_code == 409
    _suggest(db, item["id"], matter["id"])
    body = api.post(f"/inbound/{item['id']}/link/confirm", headers=as_lawyer).json()
    assert body["matter_id"] == matter["id"]
    assert body["suggested_matter_id"] is None
    assert (body["link_method"], body["status"]) == ("suggestion", "linked")


def test_reject_suggestion_and_undo_auto_link(
    api: TestClient, as_lawyer: dict[str, str], db: Session
) -> None:
    matter = make_matter(api, as_lawyer)
    item = make_inbound(api, as_lawyer)
    _suggest(db, item["id"], matter["id"])
    body = api.post(f"/inbound/{item['id']}/link/reject", headers=as_lawyer).json()
    assert body["suggested_matter_id"] is None
    assert body["extracted"]["rejected_matter_ids"] == [matter["id"]]

    row = db.get(InboundItem, uuid.UUID(item["id"]))
    assert row is not None
    row.matter_id, row.link_method, row.status = (
        uuid.UUID(matter["id"]),
        LinkMethod.FILE_NUMBER,
        InboundStatus.LINKED,
    )
    db.flush()
    body = api.post(f"/inbound/{item['id']}/link/reject", headers=as_lawyer).json()
    assert (body["matter_id"], body["link_method"], body["status"]) == (None, None, "new")
    # Nothing left to reject.
    assert api.post(f"/inbound/{item['id']}/link/reject", headers=as_lawyer).status_code == 409


def test_manual_link_is_never_undone_by_reject(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer)
    item = make_inbound(api, as_lawyer)
    body = api.patch(
        f"/inbound/{item['id']}", json={"matter_id": matter["id"]}, headers=as_lawyer
    ).json()
    assert body["link_method"] == "user"
    assert api.post(f"/inbound/{item['id']}/link/reject", headers=as_lawyer).status_code == 409


def _suggest(db: Session, item_id: str, matter_id: str) -> None:
    row = db.get(InboundItem, uuid.UUID(item_id))
    assert row is not None
    row.suggested_matter_id = uuid.UUID(matter_id)
    row.link_method = LinkMethod.CLIENT_EMAIL
    db.flush()


def test_upload_of_a_message_already_received_by_email(
    api: TestClient, as_lawyer: dict[str, str], db: Session, storage: FileStorage
) -> None:
    received = ingest_email(
        db,
        load_eml("tebligat.eml"),
        channel=Channel.EMAIL,
        source="office-mailbox",
        storage=storage,
        actor=Actor.system(),
    )
    assert received is not None
    resp = _upload(api, as_lawyer, "tebligat.eml", load_eml("tebligat.eml"), "message/rfc822")
    assert resp.status_code == 409


def test_mailbox_message_is_stored_even_if_uploaded_before(
    api: TestClient, as_lawyer: dict[str, str], db: Session, storage: FileStorage
) -> None:
    """A forged or earlier upload must never suppress mail from the mailbox."""
    resp = _upload(api, as_lawyer, "tebligat.eml", load_eml("tebligat.eml"), "message/rfc822")
    assert resp.status_code == 201
    received = ingest_email(
        db,
        load_eml("tebligat.eml"),
        channel=Channel.EMAIL,
        source="office-mailbox",
        storage=storage,
        actor=Actor.system(),
    )
    assert received is not None
