"""Web pages: approvals, the deadline page (recompute, approve) and the calendar."""

import re
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.deadlines.models import Deadline
from core.inbound.pipeline import PipelineContext, process_item
from core.packs.loader import LoadedPack
from core.proposals import ProposalStatus
from core.storage import FileStorage
from core.web.i18n import Formatter
from tests.pipeline_helpers import add_matter, receive


def _form(headers: dict[str, str], **fields: str) -> dict[str, str]:
    return {"csrf_token": headers["X-CSRF-Token"], **fields}


def _estimated(db: Session, storage: FileStorage, packs: dict[str, LoadedPack]) -> Deadline:
    add_matter(db, file_numbers={"esas": "2026/123"})
    item = receive(db, storage, "tebligat.eml")  # e-mail of 02.12.2026
    process_item(db, item, PipelineContext(packs=packs))
    return db.scalars(select(Deadline).where(Deadline.inbound_item_id == item.id)).one()


def test_estimated_deadline_is_confirmed_then_approved(
    api: TestClient,
    db: Session,
    storage: FileStorage,
    packs: dict[str, LoadedPack],
    as_lawyer: dict[str, str],
) -> None:
    deadline = _estimated(db, storage, packs)
    url = f"/approvals/deadline/{deadline.id}"

    listing = api.get("/approvals", headers=as_lawyer).text
    assert f'href="{url}"' in listing and "Tebliğ tarihi tahmini" in listing
    assert 'class="pill"' in listing  # the menu counts what waits for a decision

    page = api.get(url, headers=as_lawyer).text
    assert "21.12.2026" in page and "HMK m. 345" in page
    assert "Onaylamadan önce gerçek tarihi girip" in page
    assert f'action="{url}/approve"' not in page  # no approve button for a guessed date
    assert "TAHMİNİDİR" in page  # the pack's warning is shown as written

    # Posting anyway is refused by the service.
    refused = api.post(f"{url}/approve", data=_form(as_lawyer), headers=as_lawyer)
    assert refused.status_code == 409 and "text/html" in refused.headers["content-type"]

    resp = api.post(
        f"{url}/recompute",
        data=_form(as_lawyer, trigger_date="2026-12-08"),
        headers=as_lawyer,
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == f"{url}?done=recomputed"
    page = api.get(resp.headers["location"], headers=as_lawyer).text
    assert "Süre yeniden hesaplandı" in page
    assert "Önceki başlangıç: 07.12.2026, önceki son gün: 21.12.2026" in page
    assert "Son gün 22.12.2026 olarak onayla" in page

    api.post(f"{url}/approve", data=_form(as_lawyer), headers=as_lawyer)
    db.refresh(deadline)
    assert deadline.status is ProposalStatus.APPROVED
    assert deadline.due_date == date(2026, 12, 22)
    assert "pill" not in api.get("/approvals", headers=as_lawyer).text

    calendar = api.get("/calendar?month=2026-12", headers=as_lawyer).text
    assert f'class="dl approved" href="{url}"' in calendar


def test_recompute_can_lift_the_court_recess(api: TestClient, as_lawyer: dict[str, str]) -> None:
    body = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-07-10"}
    created = api.post("/deadlines/from-rule", json=body | {"propose": True}, headers=as_lawyer)
    url = f"/approvals/deadline/{created.json()['id']}"
    assert "07.09.2026" in api.get(url, headers=as_lawyer).text
    api.post(
        f"{url}/recompute",
        data=_form(as_lawyer, trigger_date="2026-07-10", court_recess_exempt="true"),
        headers=as_lawyer,
    )
    page = api.get(url, headers=as_lawyer).text
    assert "24.07.2026" in page and "Adli tatile tabi değil" in page


def test_staff_see_but_cannot_decide_deadlines(
    api: TestClient,
    db: Session,
    storage: FileStorage,
    packs: dict[str, LoadedPack],
    as_staff: dict[str, str],
) -> None:
    deadline = _estimated(db, storage, packs)
    url = f"/approvals/deadline/{deadline.id}"
    page = api.get(url, headers=as_staff).text
    assert "yalnızca avukatlar" in page and f'action="{url}/recompute"' not in page
    resp = api.post(
        f"{url}/recompute", data=_form(as_staff, trigger_date="2026-12-08"), headers=as_staff
    )
    assert resp.status_code == 403
    assert api.post(f"{url}/reject", data=_form(as_staff), headers=as_staff).status_code == 403


def test_tasks_are_decided_from_the_list(api: TestClient, as_staff: dict[str, str]) -> None:
    task = api.post(
        "/tasks", json={"title": "Müvekkili <ara>", "propose": True}, headers=as_staff
    ).json()
    listing = api.get("/approvals", headers=as_staff).text
    assert "Müvekkili &lt;ara&gt;" in listing

    resp = api.post(
        f"/approvals/task/{task['id']}/approve",
        data=_form(as_staff, back="/approvals"),
        headers=as_staff,
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/approvals?done=task_approve"
    assert api.get(f"/tasks/{task['id']}", headers=as_staff).json()["status"] == "approved"

    # Another site as the target is ignored.
    resp = api.post(
        f"/approvals/task/{task['id']}/complete",
        data=_form(as_staff, back="//evil.example/x"),
        headers=as_staff,
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/approvals?done=task_complete"
    again = api.post(
        f"/approvals/task/{task['id']}/complete", data=_form(as_staff), headers=as_staff
    )
    assert again.status_code == 409


def test_calendar_month(api: TestClient, as_lawyer: dict[str, str]) -> None:
    body = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-06-26"}
    api.post("/deadlines/from-rule", json=body | {"propose": True}, headers=as_lawyer)
    page = api.get("/calendar?month=2026-07", headers=as_lawyer).text
    assert "Temmuz 2026" in page and "Demokrasi ve Millî Birlik Günü" in page
    # With several packs enabled, each holiday is labelled with its pack ("TR: ...").
    assert re.search(r'title="(?:TR: )?Adli tatil', page)
    assert 'class="dl proposed"' in page and "? İstinaf başvurusu (hukuk)" in page
    assert "/calendar?month=2026-06" in page and "/calendar?month=2026-08" in page
    assert api.get("/calendar?month=July", headers=as_lawyer).status_code == 422
    assert api.get("/calendar?month=2026-13", headers=as_lawyer).status_code == 200


def test_calendar_needs_login(api: TestClient) -> None:
    resp = api.get("/calendar", follow_redirects=False)
    assert resp.status_code == 303


def test_month_and_weekday_names() -> None:
    assert Formatter("tr", "Europe/Istanbul").month(date(2026, 8, 1)) == "Ağustos 2026"
    assert Formatter("de", "Europe/Berlin").month(date(2026, 3, 1)) == "März 2026"
    assert Formatter("en", "UTC").weekday(6) == "Sun"
    assert Formatter("tr", "UTC").date("2026-12-07") == "07.12.2026"
