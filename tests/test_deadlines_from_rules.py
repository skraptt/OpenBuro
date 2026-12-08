import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import ActorKind, AuditEvent
from core.audit.service import Actor
from core.deadlines.models import Deadline
from core.inbound.ingest import ingest_email
from core.inbound.models import Channel, Classification
from core.inbound.pipeline import PipelineContext, process_item
from core.packs.loader import LoadedPack
from core.proposals import ProposalStatus
from core.storage import FileStorage
from tests.conftest import load_eml
from tests.factories import make_matter
from tests.pipeline_helpers import add_matter, ai_output, fake_provider, receive


def _deadlines(db: Session, item_id: uuid.UUID) -> list[Deadline]:
    return list(db.scalars(select(Deadline).where(Deadline.inbound_item_id == item_id)))


# --- Proposed by the pipeline --------------------------------------------------------------


def test_notice_by_email_proposes_a_deadline(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    item = receive(db, storage, "tebligat.eml")  # e-mail of 02.12.2026, gerekçeli karar
    process_item(db, item, PipelineContext(packs=packs))

    [deadline] = _deadlines(db, item.id)
    assert (deadline.pack_id, deadline.rule_id) == ("tr", "hmk.istinaf")
    assert deadline.status is ProposalStatus.PROPOSED and deadline.origin is ActorKind.SYSTEM
    assert deadline.matter_id == matter.id
    # Estimated service: 02.12 + 5 days = 07.12; + 2 weeks = 21.12.2026.
    assert deadline.trigger_date == date(2026, 12, 7)
    assert deadline.due_date == date(2026, 12, 21)
    assert deadline.computation["trigger_estimated"] is True
    assert "TAHMİNİDİR" in deadline.computation["warnings"][0]
    assert any("HMK m. 345" in s for s in deadline.computation["steps"])
    assert item.extracted["proposed_deadlines"] == ["tr/hmk.istinaf"]
    [event] = db.scalars(select(AuditEvent).where(AuditEvent.entity_id == deadline.id))
    assert event.action == "deadline.create" and event.actor_kind is ActorKind.SYSTEM
    assert event.detail["trigger_estimated"] is True

    process_item(db, item, PipelineContext(packs=packs))  # reprocess
    assert len(_deadlines(db, item.id)) == 1


def test_recess_exempt_matter_is_respected(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    matter.court_recess_exempt = True
    db.flush()
    item = receive(db, storage, "tebligat.eml")
    process_item(db, item, PipelineContext(packs=packs))
    [deadline] = _deadlines(db, item.id)
    assert deadline.due_date == date(2026, 12, 21)  # December: the flag changes nothing here


def test_no_deadline_for_ordinary_mail_spam_or_uploads(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    ordinary = receive(db, storage, "new_client.eml")
    process_item(db, ordinary, PipelineContext(packs=packs))
    assert _deadlines(db, ordinary.id) == []

    provider = fake_provider(ai_output(Classification.SPAM))
    item = receive(db, storage, "tebligat.eml")
    process_item(db, item, PipelineContext(packs=packs, provider=provider))
    assert _deadlines(db, item.id) == []

    # An upload: the date of service is unknown, so only the rule is suggested.
    uploaded = ingest_email(
        db,
        load_eml("scanned_pdf.eml").replace(b"scan-1@", b"scan-upload@"),
        channel=Channel.UPLOAD,
        source="upload",
        storage=storage,
        actor=Actor.system(),
    )
    assert uploaded is not None
    uploaded.attachment_text = "ISTANBUL 5. ASLIYE HUKUK MAHKEMESI\nGEREKCELI KARAR\nteblig"
    process_item(db, uploaded, PipelineContext(packs=packs))
    assert uploaded.extracted["pack_hints"]["tr"]["suggested_rule_ids"] == ["hmk.istinaf"]
    assert _deadlines(db, uploaded.id) == []


# --- API --------------------------------------------------------------------------------


def test_rules_and_holidays(api: TestClient, as_lawyer: dict[str, str]) -> None:
    rules = api.get("/packs/tr/rules", headers=as_lawyer).json()
    assert {"hmk.istinaf", "cmk.temyiz", "iyuk.istinaf"} <= {r["id"] for r in rules}
    holidays = api.get("/packs/tr/holidays", params={"year": 2027}, headers=as_lawyer).json()
    assert {"name": "Adli tatil", "start": "2027-07-20", "end": "2027-08-31"}.items() <= next(
        h for h in holidays if h["name"] == "Adli tatil"
    ).items()
    assert api.get("/packs/xx/rules", headers=as_lawyer).status_code == 404
    assert api.get("/packs/tr/holidays", params={"year": 1}, headers=as_lawyer).status_code == 422


def test_compute_preview_stores_nothing(
    api: TestClient, as_lawyer: dict[str, str], db: Session
) -> None:
    body = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-07-10"}
    result = api.post("/deadlines/compute", json=body, headers=as_lawyer).json()
    assert result["due_date"] == "2026-09-07"
    assert any("HMK m. 104" in s for s in result["steps"])
    exempt = api.post(
        "/deadlines/compute", json=body | {"court_recess_exempt": True}, headers=as_lawyer
    ).json()
    assert exempt["due_date"] == "2026-07-24"
    assert db.scalars(select(Deadline)).first() is None


def test_compute_uses_the_matter_flag(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer, court_recess_exempt=True)
    assert matter["court_recess_exempt"] is True
    body = {
        "pack_id": "tr",
        "rule_id": "hmk.istinaf",
        "trigger_date": "2026-07-10",
        "matter_id": matter["id"],
    }
    assert (
        api.post("/deadlines/compute", json=body, headers=as_lawyer).json()["due_date"]
        == "2026-07-24"
    )


def test_compute_errors(api: TestClient, as_lawyer: dict[str, str]) -> None:
    base = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-07-10"}
    assert (
        api.post("/deadlines/compute", json=base | {"rule_id": "x"}, headers=as_lawyer).status_code
        == 404
    )
    assert (
        api.post("/deadlines/compute", json=base | {"pack_id": "xx"}, headers=as_lawyer).status_code
        == 404
    )
    missing = base | {"matter_id": "00000000-0000-0000-0000-000000000000"}
    assert api.post("/deadlines/compute", json=missing, headers=as_lawyer).status_code == 404


def test_create_from_rule(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer)
    body = {
        "pack_id": "tr",
        "rule_id": "cmk.istinaf",
        "trigger_date": "2026-07-10",
        "matter_id": matter["id"],
        "propose": True,
    }
    resp = api.post("/deadlines/from-rule", json=body, headers=as_lawyer)
    assert resp.status_code == 201, resp.text
    deadline = resp.json()
    assert deadline["title"] == "İstinaf başvurusu (ceza) (CMK m. 273)"
    assert deadline["due_date"] == "2026-09-03"
    assert deadline["status"] == "proposed" and deadline["origin"] == "user"
    assert deadline["computation"]["rule_id"] == "cmk.istinaf"
    assert "trigger_estimated" not in deadline["computation"]

    # Created directly by a lawyer (no propose): approved straight away.
    direct = api.post(
        "/deadlines/from-rule", json=body | {"propose": False}, headers=as_lawyer
    ).json()
    assert direct["status"] == "approved"
    # The lawyer can still move the date; both dates stay in the audit log.
    moved = api.patch(
        f"/deadlines/{direct['id']}", json={"due_date": "2026-09-04"}, headers=as_lawyer
    )
    assert moved.json()["due_date"] == "2026-09-04"
    assert api.post("/deadlines/from-rule", json=body).status_code == 401


# --- Recompute from the real service date (M4) ---------------------------------------------


def _estimated(db: Session, storage: FileStorage, packs: dict[str, LoadedPack]) -> Deadline:
    add_matter(db, file_numbers={"esas": "2026/123"})
    item = receive(db, storage, "tebligat.eml")
    process_item(db, item, PipelineContext(packs=packs))
    [deadline] = _deadlines(db, item.id)
    return deadline


def test_estimated_deadline_cannot_be_approved_until_confirmed(
    db: Session,
    storage: FileStorage,
    packs: dict[str, LoadedPack],
    api: TestClient,
    as_lawyer: dict[str, str],
) -> None:
    deadline = _estimated(db, storage, packs)
    url = f"/deadlines/{deadline.id}"
    resp = api.post(f"{url}/approve", headers=as_lawyer)
    assert resp.status_code == 409 and "estimate" in resp.json()["detail"]

    # The real service date (from the e-Tebligat record) was a day later than guessed.
    resp = api.post(f"{url}/recompute", json={"trigger_date": "2026-12-08"}, headers=as_lawyer)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["trigger_date"] == "2026-12-08" and data["due_date"] == "2026-12-22"
    assert data["status"] == "proposed"  # still waiting for the decision, new date in view
    assert "trigger_estimated" not in data["computation"]
    assert not any("TAHMİNİDİR" in w for w in data["computation"]["warnings"])
    assert data["computation"]["recomputed_from"] == {
        "trigger_date": "2026-12-07",
        "due_date": "2026-12-21",
        "trigger_estimated": True,
    }
    [event] = db.scalars(
        select(AuditEvent).where(
            AuditEvent.entity_id == deadline.id, AuditEvent.action == "deadline.recompute"
        )
    )
    assert event.detail["due_date"] == {"from": "2026-12-21", "to": "2026-12-22"}
    assert event.detail["confirmed_estimate"] is True

    assert api.post(f"{url}/approve", headers=as_lawyer).json()["status"] == "approved"


def test_recompute_with_the_same_date_confirms_the_estimate(
    db: Session,
    storage: FileStorage,
    packs: dict[str, LoadedPack],
    api: TestClient,
    as_lawyer: dict[str, str],
) -> None:
    deadline = _estimated(db, storage, packs)
    url = f"/deadlines/{deadline.id}"
    data = api.post(
        f"{url}/recompute", json={"trigger_date": "2026-12-07"}, headers=as_lawyer
    ).json()
    assert data["due_date"] == "2026-12-21" and "trigger_estimated" not in data["computation"]
    assert api.post(f"{url}/approve", headers=as_lawyer).status_code == 200


def test_recompute_keeps_the_court_recess_choice(
    api: TestClient, as_lawyer: dict[str, str]
) -> None:
    body = {
        "pack_id": "tr",
        "rule_id": "hmk.istinaf",
        "trigger_date": "2026-07-03",
        "court_recess_exempt": True,
        "propose": True,
    }
    created = api.post("/deadlines/from-rule", json=body, headers=as_lawyer).json()
    assert created["due_date"] == "2026-07-17"
    url = f"/deadlines/{created['id']}/recompute"
    again = api.post(url, json={"trigger_date": "2026-07-10"}, headers=as_lawyer).json()
    assert again["due_date"] == "2026-07-24"  # still exempt from the recess
    lifted = api.post(
        url, json={"trigger_date": "2026-07-10", "court_recess_exempt": False}, headers=as_lawyer
    ).json()
    assert lifted["due_date"] == "2026-09-07"


def test_recompute_rules(
    api: TestClient, as_lawyer: dict[str, str], as_staff: dict[str, str]
) -> None:
    body = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-03-02"}
    computed = api.post("/deadlines/from-rule", json=body | {"propose": True}, headers=as_lawyer)
    url = f"/deadlines/{computed.json()['id']}/recompute"
    new = {"trigger_date": "2026-03-03"}
    assert api.post(url, json=new, headers=as_staff).status_code == 403

    by_hand = api.post(
        "/deadlines", json={"title": "Elle", "due_date": "2026-03-20"}, headers=as_lawyer
    ).json()
    resp = api.post(f"/deadlines/{by_hand['id']}/recompute", json=new, headers=as_lawyer)
    assert resp.status_code == 409 and "by hand" in resp.json()["detail"]

    deadline_id = computed.json()["id"]
    api.post(f"/deadlines/{deadline_id}/reject", headers=as_lawyer)
    assert api.post(url, json=new, headers=as_lawyer).status_code == 409
