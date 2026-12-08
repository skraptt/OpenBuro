"""Questions about a matter: run the assistant with the packs' knowledge servers."""

import uuid
from typing import Any

import anyio
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.ai.base import AIError, LLMProvider
from core.assistant.ask import PROMPT_VERSION, AskOutcome, answer_question
from core.assistant.knowledge import KnowledgeServerError, knowledge_configs, open_tools
from core.assistant.models import MatterQuestion
from core.assistant.service import (
    LANGUAGE_NAMES,
    call_model,
    matter_text,
    redactor_for,
    require_user,
)
from core.audit.models import ActorKind
from core.audit.service import Actor, record
from core.errors import AIUnavailableError, ConflictError
from core.matters.service import get_matter
from core.packs.loader import LoadedPack


def ask(
    session: Session,
    provider: LLMProvider | None,
    packs: dict[str, LoadedPack],
    matter_id: uuid.UUID,
    question: str,
    actor: Actor,
    *,
    language: str,
    redact: bool,
    knowledge_targets: dict[str, Any] | None = None,
) -> MatterQuestion:
    """Answer a question about the matter and store it. Raises AIUnavailableError.

    ``knowledge_targets`` lets tests replace a knowledge server's URL by an in-process
    MCP server.
    """
    user_id = require_user(actor)
    if not question.strip():
        raise ConflictError("the question is empty")
    matter = get_matter(session, matter_id)
    if provider is None:
        raise AIUnavailableError("off")
    text, items = matter_text(session, matter)
    redactor = redactor_for(session, packs, redact)
    configs = knowledge_configs(packs)
    ai = Actor(kind=ActorKind.AI, user_id=user_id, model=provider.model)
    detail: dict[str, object] = {
        "provider": provider.name,
        "prompt_version": PROMPT_VERSION,
        "items": len(items),
        "redaction": redact,
        "language": language,
        "knowledge_servers": [c.name for c in configs],
    }

    async def run() -> AskOutcome:
        async with open_tools(configs, knowledge_targets) as tools:
            return await answer_question(
                provider,
                text,
                question,
                tools,
                redactor=redactor,
                language=LANGUAGE_NAMES.get(language, "English"),
            )

    def call() -> AskOutcome:
        try:
            return anyio.run(run)
        except AIError:
            raise
        except BaseExceptionGroup as group:
            # anyio task groups wrap errors: surface a model error as itself.
            match, _ = group.split(AIError)
            if match is not None:
                raise match.exceptions[0] from group
            raise KnowledgeServerError() from group
        except Exception as exc:
            # The MCP connection or the server failed (network, protocol, ...).
            raise KnowledgeServerError() from exc

    outcome = call_model(session, ai, "ai.matter_question", "matter", matter.id, detail, call)
    last = outcome.turns[-1]
    entry = MatterQuestion(
        matter_id=matter.id,
        asked_by_id=user_id,
        question=question.strip(),
        answer=outcome.answer,
        provider=last.provider,
        model=last.model,
        language=language,
        consulted=[
            {"server": c.server, "tool": c.tool, "arguments": c.arguments, "error": c.is_error}
            for c in outcome.consulted
        ],
        item_ids=[str(i.id) for i in items],
        redacted=outcome.redacted,
    )
    session.add(entry)
    session.flush()
    calls: dict[str, int] = {}
    for c in outcome.consulted:
        calls[f"{c.server}/{c.tool}"] = calls.get(f"{c.server}/{c.tool}", 0) + 1
    record(
        session,
        Actor(kind=ActorKind.AI, user_id=user_id, model=last.model),
        "ai.matter_question",
        "matter",
        matter.id,
        detail
        | {
            "question_id": str(entry.id),
            "redacted": outcome.redacted,
            "redaction_counts": outcome.redaction_counts,
            # Which tools ran how often; the search terms stay in matter_questions.
            "tool_calls": calls,
            "model_turns": len(outcome.turns),
            "input_tokens": sum(t.input_tokens or 0 for t in outcome.turns),
            "output_tokens": sum(t.output_tokens or 0 for t in outcome.turns),
            "fallback_used": any(t.fallback_used for t in outcome.turns),
        },
    )
    session.commit()
    return entry


def recent_questions(
    session: Session, matter_id: uuid.UUID, limit: int = 10
) -> list[MatterQuestion]:
    return list(
        session.scalars(
            select(MatterQuestion)
            .where(MatterQuestion.matter_id == matter_id)
            .order_by(MatterQuestion.created_at.desc())
            .limit(limit)
        )
    )
