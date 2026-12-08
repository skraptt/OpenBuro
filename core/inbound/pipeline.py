"""The inbound pipeline: classify → link → act (CLAUDE.md §3).

``process_item`` runs on an item that ``core.inbound.ingest`` already normalized.
It writes to the session but never commits; the worker owns the transaction.
Without an AI provider the deterministic steps still run (pack hints, linking) and
the classification is left to the lawyer.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.ai.base import AIRefusedError, LLMProvider
from core.ai.classify import (
    PROMPT_VERSION,
    ClassificationOutput,
    ItemForAI,
    classify_item,
)
from core.ai.redact import Redactor
from core.audit.service import Actor, record
from core.channels.phone.transcribe import Transcriber, TranscriptionError
from core.deadlines import service as deadline_service
from core.deadlines.models import Deadline
from core.inbound.extract import TextStatus
from core.inbound.linking import FileNumberMatcher, Normalizer, find_link
from core.inbound.models import Classification, InboundItem, InboundStatus
from core.inbound.schemas import InboundItemRead
from core.matters.models import Client, Matter
from core.packs.interface import ClassificationHints, DeadlineContext, RedactionPattern
from core.packs.loader import LoadedPack
from core.proposals import initial_state
from core.storage import FileStorage, StorageError
from core.tasks.models import Task

log = logging.getLogger(__name__)

# Keys of InboundItem.extracted that people or channels wrote and processing must keep:
# rejected matter suggestions, the facts of a call note, a voicemail transcript.
KEPT_ON_REPROCESS = frozenset({"rejected_matter_ids", "phone_note", "transcript"})

# Statuses the pipeline may set; anything else was decided by a person and is kept.
_PIPELINE_STATUSES = (InboundStatus.NEW, InboundStatus.CLASSIFIED, InboundStatus.LINKED)


@dataclass
class PipelineContext:
    packs: dict[str, LoadedPack] = field(default_factory=dict)
    provider: LLMProvider | None = None
    redact: bool = True
    # Voicemail transcription (M6): both are needed to turn recordings into text.
    transcriber: Transcriber | None = None
    storage: FileStorage | None = None
    transcribe_language: str | None = None

    def redaction_patterns(self) -> list[RedactionPattern]:
        return [p for loaded in self.packs.values() for p in loaded.pack.redaction_patterns()]

    def file_number_normalizers(self) -> dict[str, Normalizer]:
        return {pid: loaded.pack.normalize_file_number for pid, loaded in self.packs.items()}

    def language(self) -> str:
        languages = [lang for p in self.packs.values() for lang in p.manifest.languages]
        if len(set(languages)) == 1:
            return f"the language with BCP 47 code '{languages[0]}'"
        return "the language of the item"


def collect_hints(
    packs: dict[str, LoadedPack], item: InboundItem
) -> dict[str, ClassificationHints]:
    read = InboundItemRead.model_validate(item)
    hints: dict[str, ClassificationHints] = {}
    for pack_id, loaded in packs.items():
        try:
            hints[pack_id] = loaded.pack.classify_hints(read)
        except Exception as exc:  # a pack bug must not block the inbox
            log.warning("pack %s classify_hints failed: %s", pack_id, type(exc).__name__)
    return hints


def _client_names(session: Session) -> list[str]:
    return list(session.scalars(select(Client.name)))


def _classify(
    session: Session,
    item: InboundItem,
    ctx: PipelineContext,
    provider: LLMProvider,
    hints: dict[str, Any],
) -> tuple[ClassificationOutput, str] | None:
    """The model's output and the model that actually answered, or None if it declined."""
    redactor = (
        Redactor(patterns=ctx.redaction_patterns(), names=_client_names(session))
        if ctx.redact
        else None
    )
    ai_item = ItemForAI(
        sender=item.sender,
        subject=item.subject,
        received_at=item.received_at.isoformat(),
        body_text=item.body_text,
        attachment_text=item.attachment_text,
        attachment_names=[a["filename"] for a in item.attachments if not a.get("original")],
    )
    detail: dict[str, Any] = {
        "provider": provider.name,
        "prompt_version": PROMPT_VERSION,
        "redaction": ctx.redact,
    }
    try:
        outcome = classify_item(
            provider, ai_item, hints, redactor=redactor, language=ctx.language()
        )
    except AIRefusedError as exc:
        record(
            session,
            Actor.ai(provider.model),
            "inbound.classify.refused",
            "inbound_item",
            item.id,
            detail | {"category": exc.category},
        )
        return None
    output, result = outcome.output, outcome.result
    item.classification = output.category
    item.classification_confidence = output.confidence
    item.summary = output.summary or None
    record(
        session,
        Actor.ai(result.model),
        "inbound.classify",
        "inbound_item",
        item.id,
        detail
        | {
            "redacted": outcome.redacted,
            "redaction_counts": outcome.redaction_counts,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "fallback_used": result.fallback_used,
            "classification": output.category.value,
            "confidence": output.confidence,
        },
    )
    return output, result.model


def _link(
    session: Session,
    item: InboundItem,
    hints: dict[str, ClassificationHints],
    ai: ClassificationOutput | None,
    ctx: PipelineContext,
) -> None:
    if item.matter_id is not None:
        return  # already linked (by a person, or by an earlier run): keep it
    rejected = frozenset(uuid.UUID(m) for m in item.extracted.get("rejected_matter_ids", []))
    candidate = find_link(
        session,
        item,
        exact_numbers={pid: set(h.file_numbers.values()) for pid, h in hints.items()},
        ai_numbers=set(ai.file_numbers) if ai else set(),
        matcher=FileNumberMatcher(ctx.file_number_normalizers()),
        excluded=rejected,
    )
    if candidate is None:
        return
    detail = {"matter_id": str(candidate.matter_id), "method": candidate.method.value}
    if candidate.auto:
        item.matter_id = candidate.matter_id
        item.suggested_matter_id = None
        item.link_method = candidate.method
        record(session, Actor.system(), "inbound.link.auto", "inbound_item", item.id, detail)
    elif item.suggested_matter_id != candidate.matter_id:
        item.suggested_matter_id = candidate.matter_id
        item.link_method = candidate.method
        record(session, Actor.system(), "inbound.link.suggest", "inbound_item", item.id, detail)


def _propose_tasks(
    session: Session, item: InboundItem, ai: ClassificationOutput, model: str
) -> None:
    existing = set(session.scalars(select(Task.title).where(Task.inbound_item_id == item.id)))
    actor = Actor.ai(model)
    for action in ai.suggested_actions:
        title = action.title.strip()[:500]
        if not title or title in existing:
            continue  # reprocessing must not duplicate proposals
        task = Task(
            title=title,
            description=action.description.strip() or None,
            matter_id=item.matter_id,
            inbound_item_id=item.id,
        )
        initial_state(task, actor, propose=True)
        session.add(task)
        session.flush()
        existing.add(title)
        record(
            session,
            actor,
            "task.create",
            "task",
            task.id,
            {"status": task.status.value, "inbound_item_id": str(item.id)},
        )


def _propose_deadlines(
    session: Session,
    item: InboundItem,
    ctx: PipelineContext,
    hints: dict[str, ClassificationHints],
) -> dict[str, Any]:
    """Propose the deadlines an official notice probably starts (status 'proposed').

    The trigger date is the pack's estimate of the date of service, written into the
    deadline's warnings: the lawyer must check it before approving.

    Jurisdiction: a linked matter's pack decides. Without one, a notice claimed by
    several packs gets no proposal (the lawyer chooses); ``extracted`` records why.
    Returns what to record in ``extracted``.
    """
    proposed: list[str] = []
    record_: dict[str, Any] = {"proposed_deadlines": proposed}
    read = InboundItemRead.model_validate(item)
    matter = session.get(Matter, item.matter_id) if item.matter_id else None
    context = DeadlineContext(
        court_recess_exempt=bool(matter and matter.court_recess_exempt),
        region=matter.region if matter else None,
    )
    claims = {pid: h for pid, h in hints.items() if h.is_official_notice and h.suggested_rule_ids}
    if matter is not None and matter.pack_id:
        claims = {pid: h for pid, h in claims.items() if pid == matter.pack_id}
    elif len(claims) > 1:
        record_["jurisdiction_conflict"] = sorted(claims)
        return record_
    for pack_id, pack_hints in claims.items():
        pack = ctx.packs[pack_id].pack
        try:
            estimate = pack.estimate_service_date(read)
        except Exception as exc:
            log.warning("pack %s estimate_service_date failed: %s", pack_id, type(exc).__name__)
            continue
        if estimate is None:
            continue  # e.g. an upload: the lawyer computes the deadline with the real date
        existing = set(
            session.scalars(
                select(Deadline.rule_id).where(
                    Deadline.inbound_item_id == item.id, Deadline.pack_id == pack_id
                )
            )
        )
        for rule_id in pack_hints.suggested_rule_ids:
            proposed.append(f"{pack_id}/{rule_id}")
            if rule_id in existing:
                continue  # reprocessing must not duplicate proposals
            computation = deadline_service.compute_with(
                pack, pack_id, rule_id, estimate.date, context
            )
            deadline_service.add_computed(
                session,
                computation,
                Actor.system(),
                matter_id=item.matter_id,
                inbound_item_id=item.id,
                propose=True,
                service_estimate=estimate.explanation,
                context=context,
            )
    return record_


TRANSCRIPT_LABEL = "Transcript of the recording"


def transcribe_recordings(session: Session, item: InboundItem, ctx: PipelineContext) -> None:
    """Turn the item's recordings into text, before classification (M6).

    A recording that cannot be read is marked ``error`` and the item goes on; a model
    that cannot be loaded raises TranscriberUnavailable, so the worker retries later.
    """
    if ctx.transcriber is None or ctx.storage is None:
        return
    attachments = [dict(a) for a in item.attachments]
    pending = [i for i, a in enumerate(attachments) if a.get("text_status") == TextStatus.AUDIO]
    if not pending:
        return
    texts: list[str] = []
    results: list[dict[str, Any]] = []
    for index in pending:
        meta = attachments[index]
        try:
            data = ctx.storage.read(meta["storage_key"])
            transcript = ctx.transcriber.transcribe(data, language=ctx.transcribe_language)
        except (StorageError, KeyError, TranscriptionError) as exc:
            meta["text_status"] = TextStatus.ERROR.value
            results.append({"index": index, "error": type(exc).__name__})
            continue
        meta["text_status"] = TextStatus.TRANSCRIBED.value
        if transcript.text:
            texts.append(
                f"[{TRANSCRIPT_LABEL}: {meta.get('filename') or 'audio'}]\n{transcript.text}"
            )
        results.append(
            {
                "index": index,
                "language": transcript.language,
                "seconds": round(transcript.duration),
                "chars": len(transcript.text),
                "model": transcript.model,
            }
        )
    item.attachments = attachments
    item.attachment_text = "\n\n".join(t for t in (item.attachment_text, *texts) if t) or None
    item.extracted = {**item.extracted, "transcript": results}
    record(
        session,
        Actor.system(),
        "inbound.transcribe",
        "inbound_item",
        item.id,
        {
            "recordings": len(results),
            "errors": sum(1 for r in results if "error" in r),
            "model": ctx.transcriber.name,
        },
    )


def process_item(session: Session, item: InboundItem, ctx: PipelineContext) -> None:
    transcribe_recordings(session, item, ctx)
    hints = collect_hints(ctx.packs, item)
    hints_json = {pid: h.model_dump(exclude_defaults=True) for pid, h in hints.items()}
    extracted: dict[str, Any] = {k: v for k, v in item.extracted.items() if k in KEPT_ON_REPROCESS}
    extracted["pack_hints"] = hints_json

    ai: ClassificationOutput | None = None
    model = ""
    if ctx.provider is not None:
        classified = _classify(session, item, ctx, ctx.provider, hints_json)
        if classified is not None:
            ai, model = classified
    if ai is not None:
        extracted["file_numbers"] = ai.file_numbers
        extracted["deadline_mentions"] = [m.model_dump() for m in ai.deadline_mentions]

    _link(session, item, hints, ai, ctx)
    if ai is not None:
        _propose_tasks(session, item, ai, model)
    if ai is None or ai.category is not Classification.SPAM:
        extracted |= _propose_deadlines(session, item, ctx, hints)

    item.extracted = extracted
    item.processed_at = datetime.now(UTC)
    item.next_attempt_at = None
    item.last_error = None
    if item.status in _PIPELINE_STATUSES:
        if item.matter_id is not None:
            item.status = InboundStatus.LINKED
        elif item.classification is not None:
            item.status = InboundStatus.CLASSIFIED
        else:
            item.status = InboundStatus.NEW
    record(
        session,
        Actor.system(),
        "inbound.process",
        "inbound_item",
        item.id,
        {"status": item.status.value, "ai": ai is not None},
    )
