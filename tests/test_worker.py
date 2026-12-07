from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from core.ai.base import AITransientError
from core.ai.fake import FakeProvider
from core.audit.models import AuditEvent
from core.channels.email.imap import ImapMailbox, MailboxConfig
from core.config import Settings
from core.inbound.models import Channel, Classification, InboundItem, InboundStatus
from core.inbound.pipeline import PipelineContext
from core.packs.loader import LoadedPack
from core.storage import FileStorage
from core.worker import Worker, backoff, claim_next, describe_error, process_next
from tests.conftest import load_eml
from tests.fake_imap import PASSWORD, USER, FakeImapServer
from tests.pipeline_helpers import add_matter, ai_output, fake_provider, receive


def _failing(exc: Exception) -> FakeProvider:
    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        raise exc

    return FakeProvider(respond=respond)


def _status(item: InboundItem) -> InboundStatus:
    return item.status  # read through a function: mypy keeps attribute narrowing otherwise


def test_process_next_handles_one_item(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    item = receive(db, storage, "spam.eml")
    ctx = PipelineContext(packs=packs, provider=fake_provider(ai_output(Classification.SPAM)))
    assert process_next(db, ctx, max_attempts=3) is True
    assert item.classification is Classification.SPAM and item.processed_at is not None
    assert process_next(db, ctx, max_attempts=3) is False


def test_failures_are_retried_then_marked_failed(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    item = receive(db, storage, "new_client.eml")
    # The exception text contains message content: it must not reach the database or logs.
    ctx = PipelineContext(packs=packs, provider=_failing(RuntimeError("Zeynep Deneme 0532")))

    assert process_next(db, ctx, max_attempts=2)
    assert item.attempts == 1 and item.status is InboundStatus.NEW
    assert item.last_error == "RuntimeError"
    assert item.next_attempt_at is not None and item.next_attempt_at > datetime.now(UTC)
    assert claim_next(db) is None  # waiting for its backoff
    db.rollback()

    item.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert process_next(db, ctx, max_attempts=2)
    assert _status(item) is InboundStatus.FAILED and item.attempts == 2
    events = db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == item.id))
    assert "inbound.failed" in list(events)
    assert claim_next(db) is None  # failed items leave the queue
    db.rollback()


def test_error_descriptions_never_carry_content() -> None:
    assert describe_error(ValueError("Ayşe'nin TCKN'si 12345678950")) == "ValueError"
    assert describe_error(AITransientError("anthropic: RateLimitError")) == (
        "AITransientError: anthropic: RateLimitError"
    )


def test_backoff_grows_and_is_capped() -> None:
    assert backoff(1) == timedelta(seconds=30)
    assert backoff(3) == timedelta(seconds=120)
    assert backoff(50) == timedelta(hours=6)


def test_items_are_claimed_with_skip_locked(engine: Engine) -> None:
    with Session(engine) as setup:
        item = InboundItem(
            channel=Channel.MANUAL,
            received_at=datetime.now(UTC),
            attachments=[],
            references=[],
            extracted={},
        )
        setup.add(item)
        setup.commit()
        item_id = item.id
    try:
        with Session(engine) as a, Session(engine) as b:
            claimed = claim_next(a)
            assert claimed is not None and claimed.id == item_id
            assert claim_next(b) is None  # locked by a: another worker skips it
            a.rollback()
            again = claim_next(b)
            assert again is not None and again.id == item_id
            b.rollback()
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(InboundItem).where(InboundItem.id == item_id))
            cleanup.commit()


def test_worker_end_to_end(db: Session, storage: FileStorage, packs: dict[str, LoadedPack]) -> None:
    """Mailbox → inbound items → pipeline, without AI."""
    matter = add_matter(db, file_numbers={"esas": "2026/123"})

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db

    with FakeImapServer({1: load_eml("tebligat.eml"), 2: load_eml("reply.eml")}) as server:
        mailbox = ImapMailbox(
            MailboxConfig(
                host="127.0.0.1", port=server.port, user=USER, password=PASSWORD, use_ssl=False
            )
        )
        worker = Worker(
            Settings(imap_source="office-mailbox"),
            session_factory,  # type: ignore[arg-type]
            PipelineContext(packs=packs),
            mailbox,
            storage,
        )
        worker.poll_once()
        assert worker.drain() == 2

    items = list(db.scalars(select(InboundItem).order_by(InboundItem.received_at)))
    assert [i.matter_id for i in items] == [matter.id, matter.id]
    assert [i.status for i in items] == [InboundStatus.LINKED, InboundStatus.LINKED]
