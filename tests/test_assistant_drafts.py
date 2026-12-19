"""AI reply drafts: what the model sees, editing, the unsent .eml, the audit log."""

import email
from email import policy

from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.ai.fake import FakeProvider
from core.assistant import replies
from core.assistant.drafts import DraftOutput
from core.assistant.models import ReplyDraft
from core.audit.models import ActorKind, AuditEvent
from core.audit.service import Actor
from core.errors import AIUnavailableError
from core.inbound.models import InboundItem
from core.packs.loader import LoadedPack
from core.storage import FileStorage
from core.users.models import User
from tests.fixtures.generate import SYNTHETIC_TCKN
from tests.pipeline_helpers import add_client, add_matter, receive


def _provider(seen: list[str], subject: str = "Re: Tebligat") -> FakeProvider:
    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        seen.extend([system, user])
        return DraftOutput(
            subject=subject,
            body=(
                "Sayın [NAME_1],\n\nBelgelerinizi aldık. [DATE] tarihinde görüşelim.\n\n[SIGNATURE]"
            ),
            notes=["Görüşme tarihini doldurun."],
        )

    return FakeProvider(respond=respond, model="fake-draft-1")


def _item(db: Session, storage: FileStorage) -> InboundItem:
    client = add_client(db, name="Deneme Müvekkil")
    matter = add_matter(db, client, file_numbers={"esas": "2026/123"}, title="Kira davası")
    item = receive(db, storage, "tebligat.eml")
    item.body_text = f"{item.body_text}\nDeneme Müvekkil, TCKN {SYNTHETIC_TCKN}"
    item.matter_id = matter.id
    db.flush()
    return item


def test_draft_is_redacted_restored_and_audited(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack], lawyer: User
) -> None:
    item = _item(db, storage)
    seen: list[str] = []
    draft = replies.generate_draft(
        db,
        _provider(seen),
        packs,
        item.id,
        Actor.user(lawyer.id, role="lawyer"),
        instruction="Deneme Müvekkil'e belgeleri aldığımızı yaz",
        language="auto",
        redact=True,
    )
    system, user = seen
    assert "Deneme Müvekkil" not in user and SYNTHETIC_TCKN not in user
    assert "<instruction>\n[NAME_1]'e belgeleri aldığımızı yaz" in user
    assert "the language of the incoming message" in system
    assert "Title: Kira davası" in user and "esas: 2026/123" in user
    assert "never send" in system.lower() or "never sends" in system.lower()
    assert draft.body.startswith("Sayın Deneme Müvekkil,") and "[SIGNATURE]" in draft.body
    assert draft.notes == ["Görüşme tarihini doldurun."] and draft.redacted and not draft.edited

    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "ai.reply_draft")).one()
    assert event.actor_kind is ActorKind.AI and event.actor_user_id == lawyer.id
    assert event.model == "fake-draft-1" and event.detail["instruction"] is True
    assert "Müvekkil" not in str(event.detail)


def test_language_choice(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack], lawyer: User
) -> None:
    item = _item(db, storage)
    seen: list[str] = []
    replies.generate_draft(
        db,
        _provider(seen),
        packs,
        item.id,
        Actor.user(lawyer.id),
        instruction=None,
        language="de",
        redact=True,
    )
    assert "in German" in seen[0] and "(none: write a suitable reply)" in seen[1]


def test_ai_off(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack], lawyer: User
) -> None:
    item = _item(db, storage)
    try:
        replies.generate_draft(
            db,
            None,
            packs,
            item.id,
            Actor.user(lawyer.id),
            instruction=None,
            language="auto",
            redact=True,
        )
    except AIUnavailableError as exc:
        assert exc.reason == "off"
    else:
        raise AssertionError("expected AIUnavailableError")


def test_eml_is_an_unsent_reply_and_safe(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack], lawyer: User
) -> None:
    item = _item(db, storage)
    actor = Actor.user(lawyer.id)
    # A subject with a line break must not become a second header.
    draft = replies.generate_draft(
        db,
        _provider([], subject="Re: X\r\nBcc: evil@example.test"),
        packs,
        item.id,
        actor,
        instruction=None,
        language="auto",
        redact=True,
    )
    assert "\n" not in draft.subject
    raw = replies.to_eml(db, draft, actor)
    message = email.message_from_bytes(raw, policy=policy.default)
    assert message["X-Unsent"] == "1"
    assert message["Bcc"] is None
    assert message["In-Reply-To"] == item.message_id
    assert message["To"] and message["From"] is None
    assert "Belgelerinizi aldık" in message.get_content()
    actions = list(db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == draft.id)))
    assert actions == ["reply_draft.download"]


def test_api_drafts(
    api: TestClient, db: Session, storage: FileStorage, as_staff: dict[str, str]
) -> None:
    item = _item(db, storage)
    url = f"/inbound/{item.id}/reply-drafts"
    assert api.post(url, json={}, headers=as_staff).status_code == 503
    api.app.state.ai_provider = _provider([])  # type: ignore[attr-defined]
    assert api.post(url, json={"language": "fr"}, headers=as_staff).status_code == 422
    created = api.post(url, json={"instruction": "kısa yaz"}, headers=as_staff)
    assert created.status_code == 201, created.text
    assert api.get(url, headers=as_staff).json()[0]["id"] == created.json()["id"]


def test_web_drafts(
    api: TestClient, db: Session, storage: FileStorage, as_lawyer: dict[str, str]
) -> None:
    item = _item(db, storage)
    url = f"/inbox/{item.id}"
    form = {"csrf_token": as_lawyer["X-CSRF-Token"]}
    assert "Yapay zekâ kapalı" in api.get(url, headers=as_lawyer).text
    resp = api.post(f"{url}/drafts", data=form, headers=as_lawyer, follow_redirects=False)
    assert resp.headers["location"] == f"{url}?ai_error=off#drafts"

    api.app.state.ai_provider = _provider([])  # type: ignore[attr-defined]
    resp = api.post(
        f"{url}/drafts",
        data=form | {"instruction": "teşekkür et", "language": "xx"},  # unknown → auto
        headers=as_lawyer,
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"{url}?done=draft_created#drafts"
    draft = db.scalars(select(ReplyDraft)).one()
    assert draft.language == "auto"
    page = api.get(f"{url}?done=draft_created", headers=as_lawyer).text
    assert "Görüşme tarihini doldurun." in page and 'data-copy="draft-body-' in page
    assert "OpenBüro bu taslağı göndermez" in page

    # The lawyer edits it.
    resp = api.post(
        f"/inbox/drafts/{draft.id}",
        data=form | {"subject": "Re: Tebligat", "body": "Düzeltilmiş <metin>"},
        headers=as_lawyer,
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"{url}?done=draft_saved#drafts"
    db.refresh(draft)
    assert draft.edited and draft.body == "Düzeltilmiş <metin>"
    assert "Düzeltilmiş &lt;metin&gt;" in api.get(url, headers=as_lawyer).text

    eml = api.get(f"/inbox/drafts/{draft.id}/eml", headers=as_lawyer)
    assert eml.headers["content-type"] == "message/rfc822"
    assert eml.headers["content-disposition"].startswith("attachment")
    assert b"X-Unsent: 1" in eml.content

    resp = api.post(
        f"/inbox/drafts/{draft.id}/delete", data=form, headers=as_lawyer, follow_redirects=False
    )
    assert resp.headers["location"] == f"{url}?done=draft_deleted#drafts"
    assert db.scalars(select(ReplyDraft)).first() is None
