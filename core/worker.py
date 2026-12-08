"""Background worker: ``python -m core.worker``.

Polls the firm's mailbox (read-only) and runs pending inbound items through the
pipeline. Several workers may run side by side: items are claimed with
``FOR UPDATE SKIP LOCKED``. A failing item is retried with exponential backoff and
marked ``failed`` after ``OPENBURO_WORKER_MAX_ATTEMPTS`` attempts. Logs carry ids and
error types only, never message content.
"""

import logging
import signal
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import FrameType

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

# Register every model with SQLAlchemy. The worker imports no API router, so without this
# the users table is unknown and every flush fails on the audit log's foreign key to it.
import core.models  # noqa: F401
from core.ai.base import AIConfigError, AIError
from core.ai.factory import build_provider
from core.audit.service import Actor, record
from core.channels.email.imap import ImapMailbox, MailboxConfig, MailboxError, poll_mailbox
from core.channels.phone.transcribe import build_transcriber
from core.config import Settings, get_settings
from core.db import _session_factory
from core.inbound.models import InboundItem, InboundStatus
from core.inbound.pipeline import PipelineContext, process_item
from core.packs.loader import PackLoadError, discover
from core.storage import FileStorage, StorageError

log = logging.getLogger("openburo.worker")

BACKOFF_BASE = timedelta(seconds=30)
BACKOFF_MAX = timedelta(hours=6)
# Errors whose message we wrote ourselves and that cannot carry document content.
_SAFE_MESSAGES = (AIError, StorageError, MailboxError)


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, _SAFE_MESSAGES):
        return f"{type(exc).__name__}: {exc}"[:500]
    return type(exc).__name__


def backoff(attempts: int) -> timedelta:
    delay: timedelta = BACKOFF_BASE * (2 ** min(max(0, attempts - 1), 20))
    return min(delay, BACKOFF_MAX)


def claim_next(session: Session) -> InboundItem | None:
    now = datetime.now(UTC)
    stmt = (
        select(InboundItem)
        .where(
            InboundItem.processed_at.is_(None),
            InboundItem.status.not_in([InboundStatus.FAILED, InboundStatus.ARCHIVED]),
            or_(InboundItem.next_attempt_at.is_(None), InboundItem.next_attempt_at <= now),
        )
        .order_by(InboundItem.received_at, InboundItem.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return session.scalar(stmt)


def process_next(session: Session, ctx: PipelineContext, max_attempts: int) -> bool:
    """Process one pending item in its own transaction. False if the queue is empty."""
    item = claim_next(session)
    if item is None:
        session.rollback()
        return False
    try:
        with session.begin_nested():
            process_item(session, item, ctx)
    except Exception as exc:
        # The savepoint is rolled back; the row lock is still ours, so no other worker
        # can pick the item up before the failure is recorded.
        item.attempts += 1
        item.last_error = describe_error(exc)
        if item.attempts >= max_attempts:
            item.status = InboundStatus.FAILED
            record(
                session,
                Actor.system(),
                "inbound.failed",
                "inbound_item",
                item.id,
                {"attempts": item.attempts, "error": type(exc).__name__},
            )
        else:
            item.next_attempt_at = datetime.now(UTC) + backoff(item.attempts)
        log.warning(
            "inbound item %s failed (attempt %d): %s", item.id, item.attempts, type(exc).__name__
        )
    session.commit()
    return True


class Worker:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Session],
        ctx: PipelineContext,
        mailbox: ImapMailbox | None,
        storage: FileStorage,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.ctx = ctx
        self.mailbox = mailbox
        self.storage = storage
        self.stopping = False
        self._next_poll = 0.0

    def poll_once(self) -> None:
        if self.mailbox is None or time.monotonic() < self._next_poll:
            return
        self._next_poll = time.monotonic() + self.settings.imap_poll_seconds
        try:
            with self.session_factory() as session:
                created = poll_mailbox(
                    session,
                    self.mailbox,
                    source=self.settings.imap_source,
                    storage=self.storage,
                )
            if created:
                log.info("mailbox %s: %d new message(s)", self.settings.imap_source, created)
        except Exception as exc:  # network trouble must not stop processing
            log.warning("mailbox poll failed: %s", describe_error(exc))

    def drain(self, limit: int = 100) -> int:
        handled = 0
        while handled < limit and not self.stopping:
            with self.session_factory() as session:
                if not process_next(session, self.ctx, self.settings.worker_max_attempts):
                    break
            handled += 1
        return handled

    def run_forever(self) -> None:
        while not self.stopping:
            self.poll_once()
            if not self.drain():
                time.sleep(self.settings.worker_idle_seconds)

    def stop(self, signum: int, frame: FrameType | None) -> None:
        log.info("stopping after the current item")
        self.stopping = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    # Refuse to start on a broken pack or unsafe AI settings (external provider without opt-in).
    try:
        packs = discover(settings.packs_dir, settings.enabled_pack_ids())
        provider = build_provider(settings)
    except (PackLoadError, AIConfigError) as exc:
        log.error("cannot start: %s", exc)
        sys.exit(2)
    config = MailboxConfig.from_settings(settings)
    storage = FileStorage(settings.storage_dir)
    transcriber = build_transcriber(settings)
    worker = Worker(
        settings,
        _session_factory(),
        PipelineContext(
            packs=packs,
            provider=provider,
            redact=settings.ai_redact,
            transcriber=transcriber,
            storage=storage,
            transcribe_language=settings.whisper_language or None,
        ),
        ImapMailbox(config) if config else None,
        storage,
    )
    log.info(
        "worker started: packs=%s ai=%s mailbox=%s transcription=%s",
        ",".join(packs) or "-",
        f"{provider.name}:{provider.model}" if provider else "off",
        settings.imap_source if config else "off",
        transcriber.name if transcriber else "off",
    )
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
