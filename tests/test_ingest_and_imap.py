from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.audit.service import Actor
from core.channels.email.imap import ImapMailbox, MailboxConfig, poll_mailbox
from core.inbound.ingest import ingest_email
from core.inbound.models import Channel, InboundItem, InboundStatus, MailboxCursor
from core.storage import FileStorage
from tests.conftest import load_eml
from tests.fake_imap import PASSWORD, USER, FakeImapServer

SOURCE = "office-mailbox"


def _ingest(db: Session, storage: FileStorage, name: str) -> InboundItem | None:
    return ingest_email(
        db,
        load_eml(name),
        channel=Channel.EMAIL,
        source=SOURCE,
        storage=storage,
        actor=Actor.system(),
    )


def _count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(InboundItem)) or 0


def test_ingest_email_with_pdf(db: Session, storage: FileStorage) -> None:
    item = _ingest(db, storage, "tebligat.eml")
    assert item is not None
    assert item.status is InboundStatus.NEW and item.processed_at is None
    assert item.external_id == item.message_id == "<tebligat-2026-123@tebligat.test>"
    original, pdf = item.attachments
    assert original["original"] is True and original["filename"] == "original.eml"
    assert storage.read(original["storage_key"]) == load_eml("tebligat.eml")
    assert pdf["filename"] == "karar-2026-123.pdf"
    assert pdf["text_status"] == "extracted"
    assert item.attachment_text is not None and "Esas No: 2026/123" in item.attachment_text
    [event] = db.scalars(select(AuditEvent).where(AuditEvent.entity_id == item.id))
    assert event.action == "inbound.receive"
    # The audit log holds metadata only, never content.
    assert event.detail == {"channel": "email", "source": SOURCE, "attachments": 2}


def test_scanned_pdf_is_marked_no_text(db: Session, storage: FileStorage) -> None:
    item = _ingest(db, storage, "scanned_pdf.eml")
    assert item is not None
    assert item.attachments[1]["text_status"] == "no_text"
    assert item.attachment_text is None


def test_ingest_is_idempotent(db: Session, storage: FileStorage) -> None:
    assert _ingest(db, storage, "new_client.eml") is not None
    assert _ingest(db, storage, "new_client.eml") is None
    assert _count(db) == 1


def test_message_without_message_id_uses_content_hash(db: Session, storage: FileStorage) -> None:
    raw = b"From: a@b.test\r\nSubject: no id\r\n\r\nbody\r\n"
    first = ingest_email(
        db, raw, channel=Channel.EMAIL, source=SOURCE, storage=storage, actor=Actor.system()
    )
    assert first is not None and first.external_id is not None
    assert first.external_id.startswith("sha256:")
    again = ingest_email(
        db, raw, channel=Channel.EMAIL, source=SOURCE, storage=storage, actor=Actor.system()
    )
    assert again is None


def _mailbox(server: FakeImapServer) -> ImapMailbox:
    return ImapMailbox(
        MailboxConfig(
            host="127.0.0.1",
            port=server.port,
            user=USER,
            password=PASSWORD,
            use_ssl=False,
            timeout=5,
        )
    )


def test_poll_mailbox_reads_only_new_messages(db: Session, storage: FileStorage) -> None:
    messages = {3: load_eml("new_client.eml"), 7: load_eml("tebligat.eml")}
    with FakeImapServer(messages, uidvalidity=4242) as server:
        mailbox = _mailbox(server)
        assert poll_mailbox(db, mailbox, source=SOURCE, storage=storage) == 2
        cursor = db.get(MailboxCursor, SOURCE)
        assert cursor is not None and (cursor.uidvalidity, cursor.last_uid) == (4242, 7)

        # Nothing new: "8:*" still returns UID 7, which must be skipped.
        assert poll_mailbox(db, mailbox, source=SOURCE, storage=storage) == 0
        assert server.commands.count("UID FETCH 7 (BODY.PEEK[])") == 1

        server.messages[9] = load_eml("spam.eml")
        assert poll_mailbox(db, mailbox, source=SOURCE, storage=storage) == 1
        assert _count(db) == 3

        # The mailbox is never changed: read-only EXAMINE, PEEK fetches, nothing else.
        verbs = {
            c.split(" (")[0].split(" ")[0] if not c.startswith("UID") else " ".join(c.split()[:2])
            for c in server.commands
        }
        assert verbs <= {"CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}
        assert all("PEEK" in c for c in server.commands if c.startswith("UID FETCH"))


def test_uidvalidity_change_rereads_without_duplicates(db: Session, storage: FileStorage) -> None:
    with FakeImapServer({1: load_eml("new_client.eml")}, uidvalidity=1) as server:
        mailbox = _mailbox(server)
        assert poll_mailbox(db, mailbox, source=SOURCE, storage=storage) == 1
        server.set_uidvalidity(2)
        server.messages[2] = load_eml("reply.eml")
        assert poll_mailbox(db, mailbox, source=SOURCE, storage=storage) == 1
        cursor = db.get(MailboxCursor, SOURCE)
        assert cursor is not None and (cursor.uidvalidity, cursor.last_uid) == (2, 2)
    assert _count(db) == 2


def test_wrong_password_is_reported(db: Session, storage: FileStorage) -> None:
    import imaplib

    import pytest

    with FakeImapServer({}) as server:
        mailbox = ImapMailbox(
            MailboxConfig(
                host="127.0.0.1", port=server.port, user=USER, password="x", use_ssl=False
            )
        )
        with pytest.raises(imaplib.IMAP4.error):
            poll_mailbox(db, mailbox, source=SOURCE, storage=storage)
