"""Matter summaries: generate, store, read. Callers pass the provider (None = AI off)."""

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.ai.base import AIError, AIRefusedError, LLMProvider
from core.ai.redact import Redactor
from core.assistant.models import MatterSummary
from core.assistant.summary import (
    MAX_ITEMS,
    PROMPT_VERSION,
    DeadlineText,
    ItemText,
    MatterText,
    summarize_matter,
)
from core.audit.models import ActorKind
from core.audit.service import Actor, record
from core.deadlines.models import Deadline
from core.errors import AIUnavailableError, ForbiddenError
from core.inbound.models import InboundItem
from core.matters.models import Client, Matter
from core.matters.service import get_matter
from core.packs.loader import LoadedPack
from core.proposals import ProposalStatus
from core.tasks.models import Task

log = logging.getLogger(__name__)

LANGUAGE_NAMES = {"tr": "Turkish", "de": "German", "en": "English"}
OPEN = (ProposalStatus.PROPOSED, ProposalStatus.APPROVED)


def call_model[R](
    session: Session,
    ai: Actor,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    detail: dict[str, object],
    call: Callable[[], R],
) -> R:
    """Run a model call; a refusal or failure is audited and becomes AIUnavailableError."""
    try:
        return call()
    except AIRefusedError as exc:
        record(
            session,
            ai,
            f"{action}.refused",
            entity_type,
            entity_id,
            detail | {"category": exc.category},
        )
        session.commit()
        raise AIUnavailableError("refused") from exc
    except AIError as exc:
        log.warning("%s failed: %s", action, exc)
        record(
            session,
            ai,
            f"{action}.failed",
            entity_type,
            entity_id,
            detail | {"error": type(exc).__name__},
        )
        session.commit()
        raise AIUnavailableError(getattr(exc, "reason", "failed")) from exc


def require_user(actor: Actor) -> uuid.UUID:
    if actor.kind is not ActorKind.USER or actor.user_id is None:
        raise ForbiddenError("only a user can ask the assistant")
    return actor.user_id


def redactor_for(session: Session, packs: dict[str, LoadedPack], enabled: bool) -> Redactor | None:
    """Pack patterns plus the names of all the firm's clients; None if redaction is off."""
    if not enabled:
        return None
    patterns = [p for loaded in packs.values() for p in loaded.pack.redaction_patterns()]
    return Redactor(patterns=patterns, names=session.scalars(select(Client.name)))


def matter_text(session: Session, matter: Matter) -> tuple[MatterText, list[InboundItem]]:
    client = session.get(Client, matter.client_id)
    recent = list(
        session.scalars(
            select(InboundItem)
            .where(InboundItem.matter_id == matter.id)
            .order_by(InboundItem.received_at.desc())
            .limit(MAX_ITEMS)
        )
    )
    items = list(reversed(recent))  # oldest first: the model reads the story in order
    deadlines = session.scalars(
        select(Deadline)
        .where(Deadline.matter_id == matter.id, Deadline.status.in_(OPEN))
        .order_by(Deadline.due_date)
    )
    tasks = session.scalars(
        select(Task.title).where(Task.matter_id == matter.id, Task.status.in_(OPEN))
    )
    text = MatterText(
        title=matter.title,
        client=client.name if client else "",
        status=matter.status.value,
        court=matter.court,
        file_numbers=matter.file_numbers,
        notes=matter.notes,
        deadlines=[DeadlineText(d.due_date, d.title, d.status.value) for d in deadlines],
        tasks=list(tasks),
        items=[
            ItemText(i.received_at, i.sender, i.subject, i.summary, i.body_text, i.attachment_text)
            for i in items
        ],
    )
    return text, items


def generate_summary(
    session: Session,
    provider: LLMProvider | None,
    packs: dict[str, LoadedPack],
    matter_id: uuid.UUID,
    actor: Actor,
    *,
    language: str,
    redact: bool,
) -> MatterSummary:
    """Ask the model for a summary of the matter and store it. Raises AIUnavailableError."""
    require_user(actor)
    matter = get_matter(session, matter_id)
    if provider is None:
        raise AIUnavailableError("off")
    text, items = matter_text(session, matter)
    redactor = redactor_for(session, packs, redact)
    # The AI acts on the user's request: the audit event names both.
    ai = Actor(kind=ActorKind.AI, user_id=actor.user_id, model=provider.model)
    detail: dict[str, object] = {
        "provider": provider.name,
        "prompt_version": PROMPT_VERSION,
        "items": len(items),
        "redaction": redact,
        "language": language,
    }
    outcome = call_model(
        session,
        ai,
        "ai.matter_summary",
        "matter",
        matter.id,
        detail,
        lambda: summarize_matter(
            provider, text, redactor=redactor, language=LANGUAGE_NAMES.get(language, "English")
        ),
    )
    result = outcome.result
    summary = MatterSummary(
        matter_id=matter.id,
        requested_by_id=actor.user_id,
        provider=result.provider,
        model=result.model,
        language=language,
        content=outcome.output.model_dump(mode="json"),
        item_ids=[str(i.id) for i in items],
        items_until=items[-1].received_at if items else None,
        redacted=outcome.redacted,
    )
    session.add(summary)
    session.flush()
    record(
        session,
        Actor(kind=ActorKind.AI, user_id=actor.user_id, model=result.model),
        "ai.matter_summary",
        "matter",
        matter.id,
        detail
        | {
            "summary_id": str(summary.id),
            "redacted": outcome.redacted,
            # Counts per kind only: the values themselves never leave the request.
            "redaction_counts": outcome.redaction_counts,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "fallback_used": result.fallback_used,
        },
    )
    session.commit()
    return summary


def latest_summary(session: Session, matter_id: uuid.UUID) -> MatterSummary | None:
    return session.scalars(
        select(MatterSummary)
        .where(MatterSummary.matter_id == matter_id)
        .order_by(MatterSummary.created_at.desc())
        .limit(1)
    ).first()


def is_stale(session: Session, summary: MatterSummary) -> bool:
    """New items arrived for the matter since the summary was made."""
    newest = session.scalar(
        select(func.max(InboundItem.received_at)).where(InboundItem.matter_id == summary.matter_id)
    )
    if newest is None:
        return False
    return summary.items_until is None or newest > summary.items_until
