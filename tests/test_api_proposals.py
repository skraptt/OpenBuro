"""Tasks and deadlines: 'AI proposes, the lawyer decides'."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.deadlines.schemas import DeadlineCreate
from core.deadlines.service import act_on_deadline, create_deadline
from core.errors import ForbiddenError
from core.proposals import ProposalAction
from core.users.models import User
from tests.factories import make_inbound, make_matter

DEADLINE = {"title": "İstinaf süresi (örnek)", "due_date": "2027-01-15"}
TASK = {"title": "Müvekkili ara (örnek)"}


@pytest.mark.parametrize(("path", "body"), [("/tasks", TASK), ("/deadlines", DEADLINE)])
def test_user_created_records_are_approved(
    api: TestClient, as_lawyer: dict[str, str], lawyer: User, path: str, body: dict[str, str]
) -> None:
    created = api.post(path, json=body, headers=as_lawyer).json()
    assert created["status"] == "approved"
    assert created["origin"] == "user"
    assert created["decided_by_id"] == str(lawyer.id)


@pytest.mark.parametrize(("path", "body"), [("/tasks", TASK), ("/deadlines", DEADLINE)])
def test_proposal_lifecycle(
    api: TestClient, as_lawyer: dict[str, str], path: str, body: dict[str, str]
) -> None:
    created = api.post(path, json=body | {"propose": True}, headers=as_lawyer).json()
    assert created["status"] == "proposed"
    rid = created["id"]

    assert api.post(f"{path}/{rid}/complete", headers=as_lawyer).status_code == 409
    assert api.post(f"{path}/{rid}/approve", headers=as_lawyer).json()["status"] == "approved"
    assert api.post(f"{path}/{rid}/approve", headers=as_lawyer).status_code == 409
    assert api.post(f"{path}/{rid}/complete", headers=as_lawyer).json()["status"] == "done"
    assert api.patch(f"{path}/{rid}", json={"title": "x"}, headers=as_lawyer).status_code == 409

    actions = [
        e["action"] for e in api.get("/audit", params={"entity_id": rid}, headers=as_lawyer).json()
    ]
    entity = path.strip("/").rstrip("s")
    assert sorted(actions) == sorted(
        [f"{entity}.create", f"{entity}.approve", f"{entity}.complete"]
    )


@pytest.mark.parametrize(("path", "body"), [("/tasks", TASK), ("/deadlines", DEADLINE)])
def test_rejected_cannot_be_approved(
    api: TestClient, as_lawyer: dict[str, str], path: str, body: dict[str, str]
) -> None:
    rid = api.post(path, json=body | {"propose": True}, headers=as_lawyer).json()["id"]
    assert api.post(f"{path}/{rid}/reject", headers=as_lawyer).json()["status"] == "rejected"
    assert api.post(f"{path}/{rid}/approve", headers=as_lawyer).status_code == 409


def test_unknown_action(api: TestClient, as_lawyer: dict[str, str]) -> None:
    rid = api.post("/tasks", json=TASK, headers=as_lawyer).json()["id"]
    assert api.post(f"/tasks/{rid}/delete", headers=as_lawyer).status_code == 422


def test_decisions_require_a_user(api: TestClient, as_lawyer: dict[str, str]) -> None:
    rid = api.post("/tasks", json=TASK | {"propose": True}, headers=as_lawyer).json()["id"]
    assert api.post(f"/tasks/{rid}/approve").status_code == 401


def test_ai_cannot_approve(db: Session, lawyer: User) -> None:
    deadline = create_deadline(
        db, DeadlineCreate(title="AI önerisi", due_date="2027-02-01"), Actor.ai("test-model")
    )
    assert deadline.status.value == "proposed"
    with pytest.raises(ForbiddenError):
        act_on_deadline(db, deadline.id, ProposalAction.APPROVE, Actor.ai("test-model"))
    approved = act_on_deadline(
        db, deadline.id, ProposalAction.APPROVE, Actor.user(lawyer.id, role="lawyer")
    )
    assert approved.decided_by_id == lawyer.id


def test_ai_proposal_audit_records_model(
    api: TestClient, as_lawyer: dict[str, str], db: Session
) -> None:
    deadline = create_deadline(
        db, DeadlineCreate(title="AI önerisi", due_date="2027-02-01"), Actor.ai("test-model")
    )
    (event,) = api.get("/audit", params={"entity_id": str(deadline.id)}, headers=as_lawyer).json()
    assert event["actor_kind"] == "ai"
    assert event["model"] == "test-model"


def test_deadline_links_matter_and_inbound(api: TestClient, as_lawyer: dict[str, str]) -> None:
    matter = make_matter(api, as_lawyer)
    item = make_inbound(api, as_lawyer)
    body = DEADLINE | {
        "matter_id": matter["id"],
        "inbound_item_id": item["id"],
        "trigger_date": "2027-01-01",
        "pack_id": "tr",
        "rule_id": "hmk.istinaf",
    }
    created = api.post("/deadlines", json=body, headers=as_lawyer).json()
    assert created["matter_id"] == matter["id"]
    listed = api.get("/deadlines", params={"matter_id": matter["id"]}, headers=as_lawyer).json()
    assert [d["id"] for d in listed] == [created["id"]]


def test_deadline_unknown_references(api: TestClient, as_lawyer: dict[str, str]) -> None:
    missing = str(uuid.uuid4())
    for field in ("matter_id", "inbound_item_id"):
        resp = api.post("/deadlines", json=DEADLINE | {field: missing}, headers=as_lawyer)
        assert resp.status_code == 404


def test_moving_a_deadline_is_audited_with_both_dates(
    api: TestClient, as_lawyer: dict[str, str]
) -> None:
    rid = api.post("/deadlines", json=DEADLINE, headers=as_lawyer).json()["id"]
    resp = api.patch(f"/deadlines/{rid}", json={"due_date": "2027-01-20"}, headers=as_lawyer)
    assert resp.json()["due_date"] == "2027-01-20"
    events = api.get("/audit", params={"entity_id": rid}, headers=as_lawyer).json()
    update = next(e for e in events if e["action"] == "deadline.update")
    assert update["detail"]["due_date"] == {"from": "2027-01-15", "to": "2027-01-20"}


def test_deadline_list_date_range(api: TestClient, as_lawyer: dict[str, str]) -> None:
    for day in ("2027-01-10", "2027-02-10", "2027-03-10"):
        api.post("/deadlines", json=DEADLINE | {"due_date": day}, headers=as_lawyer)
    listed = api.get(
        "/deadlines", params={"due_from": "2027-02-01", "due_to": "2027-02-28"}, headers=as_lawyer
    )
    assert [d["due_date"] for d in listed.json()] == ["2027-02-10"]


def test_task_assignee_must_exist(api: TestClient, as_lawyer: dict[str, str]) -> None:
    resp = api.post("/tasks", json=TASK | {"assignee_id": str(uuid.uuid4())}, headers=as_lawyer)
    assert resp.status_code == 404


def test_task_list_filters_by_status(
    api: TestClient, as_lawyer: dict[str, str], as_staff: dict[str, str]
) -> None:
    api.post("/tasks", json=TASK, headers=as_lawyer)
    proposed = api.post("/tasks", json=TASK | {"propose": True}, headers=as_lawyer).json()
    listed = api.get("/tasks", params={"status": "proposed"}, headers=as_lawyer).json()
    assert [t["id"] for t in listed] == [proposed["id"]]
    # Tasks can be decided by anyone in the firm, staff included (only deadlines need a lawyer).
    approve = api.post(f"/tasks/{proposed['id']}/approve", headers=as_staff)
    assert approve.status_code == 200
