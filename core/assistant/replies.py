"""Reply drafts: generate with the AI, edit, export as an unsent .eml. Never sent."""

import uuid
from email.message import EmailMessage
from email.policy import SMTP

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.ai.base import LLMProvider
from core.assistant.drafts import (
    PROMPT_VERSION,
    ContextText,
    MessageText,
    draft_reply,
)
from core.assistant.models import ReplyDraft
from core.assistant.service import LANGUAGE_NAMES, OPEN, call_model, redactor_for, require_user
from core.audit.models import ActorKind
from core.audit.service import Actor, record
from core.deadlines.models import Deadline
from core.errors import AIUnavailableError, ConflictError, NotFoundError
from core.inbound.models import InboundItem
from core.inbound.service import get_item
from core.matters.models import Client, Matter
from core.packs.loader import LoadedPack

DRAFT_LANGUAGES = ("auto", *LANGUAGE_NAMES)
MAX_BODY = 100_000


def _context(session: Session, item: InboundItem) -> ContextText:
    matter = session.get(Matter, item.matter_id) if item.matter_id else None
    if matter is None:
        return ContextText(None, None, {}, [])
    client = session.get(Client, matter.client_id)
    deadlines = session.scalars(
        select(Deadline)
        .where(Deadline.matter_id == matter.id, Deadline.status.in_(OPEN))
        .order_by(Deadline.due_date)
    )
    return ContextText(
        matter.title,
        client.name if client else None,
        matter.file_numbers,
        [(d.due_date, d.title, d.status.value) for d in deadlines],
    )


def generate_draft(
    session: Session,
    provider: LLMProvider | None,
    packs: dict[str, LoadedPack],
    item_id: uuid.UUID,
    actor: Actor,
    *,
    instruction: str | None,
    language: str,
    redact: bool,
) -> ReplyDraft:
    """Ask the model for a reply draft and store it. Raises AIUnavailableError."""
    user_id = require_user(actor)
    if language not in DRAFT_LANGUAGES:
        raise ConflictError(f"unknown draft language {language!r}")
    item = get_item(session, item_id)
    if provider is None:
        raise AIUnavailableError("off")
    message = MessageText(
        item.sender, item.subject, item.received_at, item.body_text, item.attachment_text
    )
    redactor = redactor_for(session, packs, redact)
    ai = Actor(kind=ActorKind.AI, user_id=user_id, model=provider.model)
    detail: dict[str, object] = {
        "provider": provider.name,
        "prompt_version": PROMPT_VERSION,
        "redaction": redact,
        "language": language,
        "instruction": bool(instruction),
        "matter": bool(item.matter_id),
    }
    target = (
        "the language of the incoming message" if language == "auto" else LANGUAGE_NAMES[language]
    )
    outcome = call_model(
        session,
        ai,
        "ai.reply_draft",
        "inbound_item",
        item.id,
        detail,
        lambda: draft_reply(
            provider,
            message,
            _context(session, item),
            instruction=instruction,
            redactor=redactor,
            language=target,
        ),
    )
    result = outcome.result
    draft = ReplyDraft(
        inbound_item_id=item.id,
        created_by_id=user_id,
        provider=result.provider,
        model=result.model,
        language=language,
        instruction=instruction,
        subject=_one_line(outcome.output.subject)[:1000],
        body=outcome.output.body[:MAX_BODY],
        notes=outcome.output.notes,
        redacted=outcome.redacted,
        edited=False,
    )
    session.add(draft)
    session.flush()
    record(
        session,
        Actor(kind=ActorKind.AI, user_id=user_id, model=result.model),
        "ai.reply_draft",
        "inbound_item",
        item.id,
        detail
        | {
            "draft_id": str(draft.id),
            "redacted": outcome.redacted,
            "redaction_counts": outcome.redaction_counts,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "fallback_used": result.fallback_used,
        },
    )
    session.commit()
    return draft


def get_draft(session: Session, draft_id: uuid.UUID) -> ReplyDraft:
    draft = session.get(ReplyDraft, draft_id)
    if draft is None:
        raise NotFoundError("reply draft", draft_id)
    return draft


def drafts_for(session: Session, item_id: uuid.UUID) -> list[ReplyDraft]:
    return list(
        session.scalars(
            select(ReplyDraft)
            .where(ReplyDraft.inbound_item_id == item_id)
            .order_by(ReplyDraft.created_at.desc())
        )
    )


def update_draft(
    session: Session, draft_id: uuid.UUID, subject: str, body: str, actor: Actor
) -> ReplyDraft:
    require_user(actor)
    draft = get_draft(session, draft_id)
    draft.subject = _one_line(subject)[:1000]
    draft.body = body[:MAX_BODY]
    draft.edited = True
    record(session, actor, "reply_draft.update", "reply_draft", draft.id)
    session.commit()
    return draft


def delete_draft(session: Session, draft_id: uuid.UUID, actor: Actor) -> uuid.UUID:
    require_user(actor)
    draft = get_draft(session, draft_id)
    item_id = draft.inbound_item_id
    session.delete(draft)
    record(session, actor, "reply_draft.delete", "reply_draft", draft_id)
    session.commit()
    return item_id


def _one_line(text: str) -> str:
    return " ".join(text.split())


def to_eml(session: Session, draft: ReplyDraft, actor: Actor) -> bytes:
    """The draft as an unsent e-mail (X-Unsent: 1): Outlook opens it as a new message."""
    item = get_item(session, draft.inbound_item_id)
    message = EmailMessage()
    if item.sender:
        message["To"] = _one_line(item.sender)
    message["Subject"] = draft.subject
    if item.message_id:
        message["In-Reply-To"] = item.message_id
        message["References"] = " ".join([*item.references, item.message_id])
    message["X-Unsent"] = "1"
    message.set_content(draft.body)
    record(session, actor, "reply_draft.download", "reply_draft", draft.id)
    session.commit()
    return message.as_bytes(policy=SMTP)
