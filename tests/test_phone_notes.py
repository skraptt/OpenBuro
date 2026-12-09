"""Call notes: stored as inbound items, processed like mail, callback task, urgent flag."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.channels.phone.notes import PhoneNoteCreate, create_phone_note
from core.inbound.models import Channel, InboundItem, InboundStatus, LinkMethod
from core.inbound.pipeline import PipelineContext, process_item
from core.packs.loader import LoadedPack
from core.proposals import ProposalStatus
from core.tasks.models import Task
from core.users.models import User
from tests.pipeline_helpers import add_matter


def _note(**overrides: object) -> PhoneNoteCreate:
    values: dict[str, object] = {
        "caller_name": "Deneme  Arayan",
        "phone": "+90 555 000 00 00",
        "called_at": datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        "note": "Duruşma tarihini sordu. Esas 2026/123.",
    } | overrides
    return PhoneNoteCreate.model_validate(values)


def test_note_is_an_item_that_survives_processing(
    db: Session, packs: dict[str, LoadedPack], staff: User
) -> None:
    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    item = create_phone_note(db, _note(urgent=True), Actor.user(staff.id, role="staff"))
    assert item.channel is Channel.PHONE_NOTE and item.source == "phone"
    assert item.sender == "Deneme Arayan (+90 555 000 00 00)"
    assert item.status is InboundStatus.NEW and item.processed_at is None  # for the worker

    process_item(db, item, PipelineContext(packs=packs))  # the worker commits afterwards
    # Linked by the file number in the note, like a mail; the call facts are kept.
    assert item.matter_id == matter.id and item.link_method is LinkMethod.FILE_NUMBER
    assert item.extracted["phone_note"] == {
        "caller_name": "Deneme Arayan",
        "phone": "+90 555 000 00 00",
        "callback": False,
        "urgent": True,
    }
    assert db.scalars(select(Task)).first() is None
    process_item(db, item, PipelineContext(packs=packs))  # reprocessing keeps the facts too
    assert item.extracted["phone_note"]["urgent"] is True


def test_callback_task_and_chosen_matter(db: Session, staff: User) -> None:
    matter = add_matter(db)
    item = create_phone_note(
        db,
        _note(callback=True, matter_id=matter.id),
        Actor.user(staff.id, role="staff"),
        callback_title="Geri ara: Deneme Arayan",
    )
    assert item.matter_id == matter.id and item.link_method is LinkMethod.USER
    task = db.scalars(select(Task)).one()
    assert task.title == "Geri ara: Deneme Arayan"
    # The person taking the call decided: approved at once, not a proposal.
    assert task.status is ProposalStatus.APPROVED
    assert task.inbound_item_id == item.id and task.matter_id == matter.id


def test_api(api: TestClient, as_staff: dict[str, str]) -> None:
    resp = api.post(
        "/inbound/phone-notes",
        json={"called_at": "2026-12-08T09:30:00+03:00", "note": "Kısa not", "phone": "0212"},
        headers=as_staff,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["channel"] == "phone_note" and resp.json()["sender"] == "0212"
    bad = api.post(
        "/inbound/phone-notes",
        json={"called_at": "2026-12-08T09:30:00Z", "note": ""},
        headers=as_staff,
    )
    assert bad.status_code == 422


def test_web_form(api: TestClient, db: Session, as_staff: dict[str, str]) -> None:
    assert 'href="/inbox/calls/new"' in api.get("/inbox", headers=as_staff).text
    form_page = api.get("/inbox/calls/new", headers=as_staff).text
    assert 'name="called_at"' in form_page and 'type="datetime-local"' in form_page

    form = {
        "csrf_token": as_staff["X-CSRF-Token"],
        "caller_name": "Ayşe <b>Örnek</b>",
        "phone": "+90 555 111 22 33",
        "called_at": "2026-12-08T10:15",
        "note": "Belge getirecek.",
        "callback": "true",
        "urgent": "true",
    }
    resp = api.post("/inbox/calls/new", data=form, headers=as_staff, follow_redirects=False)
    assert resp.status_code == 303
    item = db.scalars(select(InboundItem)).one()
    assert resp.headers["location"] == f"/inbox/{item.id}?done=call_saved"
    # Entered in the firm's time zone (Europe/Istanbul, UTC+3).
    assert item.received_at.astimezone(UTC) == datetime(2026, 12, 8, 7, 15, tzinfo=UTC)
    assert db.scalars(select(Task)).one().title == "Geri ara: Ayşe <b>Örnek</b> (+90 555 111 22 33)"

    page = api.get(resp.headers["location"], headers=as_staff).text
    assert "Ayşe &lt;b&gt;Örnek&lt;/b&gt;" in page and 'href="tel:+905551112233"' in page
    assert "Geri arama istendi" in page
    listing = api.get("/inbox", headers=as_staff).text
    assert "Acil" in listing and "Telefon görüşmesi" in listing

    for broken, key in (({"note": " "}, "Not boş olamaz"), ({"called_at": "dün"}, "geçersiz")):
        resp = api.post("/inbox/calls/new", data=form | broken, headers=as_staff)
        assert resp.status_code == 422 and key in resp.text
        assert "Ayşe &lt;b&gt;Örnek&lt;/b&gt;" in resp.text  # input kept, escaped
