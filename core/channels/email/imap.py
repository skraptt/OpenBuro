"""Read-only IMAP polling.

The mailbox is opened with EXAMINE (read-only) and messages are fetched with
BODY.PEEK[], so the server never sets \\Seen. Nothing is flagged, moved or deleted.
Progress is kept in ``mailbox_cursors`` (UIDVALIDITY + last UID); if UIDVALIDITY
changes the whole folder is read again and the unique index on
(channel, source, external_id) drops the messages already stored.
"""

import contextlib
import imaplib
import logging
import re
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.config import Settings
from core.inbound.ingest import ingest_email, quarantine_email
from core.inbound.models import Channel, MailboxCursor
from core.storage import FileStorage

log = logging.getLogger(__name__)

FETCH_BATCH = 50


class MailboxError(Exception):
    pass


@dataclass(frozen=True)
class MailboxConfig:
    host: str
    port: int
    user: str
    password: str
    folder: str = "INBOX"
    use_ssl: bool = True
    timeout: float = 60.0

    @classmethod
    def from_settings(cls, settings: Settings) -> "MailboxConfig | None":
        if not settings.imap_host:
            return None
        return cls(
            host=settings.imap_host,
            port=settings.imap_port,
            user=settings.imap_user,
            password=settings.imap_password.get_secret_value(),
            folder=settings.imap_folder,
            use_ssl=settings.imap_ssl,
        )


@dataclass(frozen=True)
class FetchResult:
    uidvalidity: int
    messages: list[tuple[int, bytes]]  # (uid, raw message), ascending by uid


def _check(typ: str, what: str) -> None:
    if typ != "OK":
        raise MailboxError(f"IMAP {what} failed")


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


class ImapMailbox:
    def __init__(self, config: MailboxConfig) -> None:
        self.config = config

    def _connect(self) -> imaplib.IMAP4:
        c = self.config
        if c.use_ssl:
            return imaplib.IMAP4_SSL(
                c.host, c.port, ssl_context=ssl.create_default_context(), timeout=c.timeout
            )
        return imaplib.IMAP4(c.host, c.port, timeout=c.timeout)

    def fetch_new(
        self, known_uidvalidity: int | None, last_uid: int, limit: int = FETCH_BATCH
    ) -> FetchResult:
        conn = self._connect()
        try:
            _check(conn.login(self.config.user, self.config.password)[0], "LOGIN")
            _check(conn.select(_quote(self.config.folder), readonly=True)[0], "EXAMINE")
            _, data = conn.response("UIDVALIDITY")
            if not data or data[0] is None:
                raise MailboxError("server did not report UIDVALIDITY")
            uidvalidity = int(data[0])
            if uidvalidity != known_uidvalidity:
                last_uid = 0
            typ, data = conn.uid("SEARCH", "UID", f"{last_uid + 1}:*")
            _check(typ, "UID SEARCH")
            # "n:*" always includes the highest UID, even when it is below n.
            uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > last_uid)
            messages = [(uid, self._fetch(conn, uid)) for uid in uids[:limit]]
            return FetchResult(uidvalidity, messages)
        finally:
            with contextlib.suppress(imaplib.IMAP4.error, OSError):
                conn.logout()

    @staticmethod
    def _fetch(conn: imaplib.IMAP4, uid: int) -> bytes:
        typ, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
        _check(typ, "UID FETCH")
        for part in data:
            if isinstance(part, tuple) and re.search(rb"BODY\[\]", part[0]):
                return bytes(part[1])
        raise MailboxError(f"no message body returned for UID {uid}")


def poll_mailbox(
    session: Session,
    mailbox: ImapMailbox,
    *,
    source: str,
    storage: FileStorage,
    limit: int = FETCH_BATCH,
) -> int:
    """Fetch new messages into inbound_items. Commits after each message. Returns new items."""
    cursor = session.get(MailboxCursor, source)
    result = mailbox.fetch_new(
        cursor.uidvalidity if cursor else None, cursor.last_uid if cursor else 0, limit
    )
    if cursor is None:
        cursor = MailboxCursor(
            source=source,
            uidvalidity=result.uidvalidity,
            last_uid=0,
            updated_at=datetime.now(UTC),
        )
        session.add(cursor)
    elif cursor.uidvalidity != result.uidvalidity:
        log.warning("mailbox %s: UIDVALIDITY changed, re-reading the folder", source)
        cursor.uidvalidity = result.uidvalidity
        cursor.last_uid = 0
    created = 0
    for uid, raw in result.messages:
        try:
            with session.begin_nested():
                item = ingest_email(
                    session,
                    raw,
                    channel=Channel.EMAIL,
                    source=source,
                    storage=storage,
                    actor=Actor.system(),
                )
        except Exception as exc:
            # One unreadable message must not block every message after it: keep the raw
            # message as a failed item and move on. If even that fails, stop here and retry
            # this UID on the next poll.
            log.warning(
                "mailbox %s: UID %d could not be stored (%s); kept as failed",
                source,
                uid,
                type(exc).__name__,
            )
            item = quarantine_email(
                session,
                raw,
                source=source,
                storage=storage,
                actor=Actor.system(),
                error=type(exc).__name__,
            )
        created += item is not None
        cursor.last_uid = uid
        cursor.updated_at = datetime.now(UTC)
        session.commit()
    if not result.messages:
        cursor.updated_at = datetime.now(UTC)
        session.commit()
    return created
