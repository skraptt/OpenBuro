"""Run the worker the way a firm does: ``python -m core.worker`` in its own process.

In-process tests import the API app, which registers every model as a side effect.
The worker imports no router, so these tests start a fresh interpreter to catch
anything that only works because of that side effect.
"""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.config import REPO_ROOT
from core.inbound.models import InboundItem, InboundStatus, LinkMethod, MailboxCursor
from tests.conftest import load_eml
from tests.fake_imap import PASSWORD, USER, FakeImapServer
from tests.pipeline_helpers import add_matter

SCHEMA = "worker_e2e"


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENBURO_")}
    return env | extra


def test_worker_module_knows_every_table() -> None:
    code = (
        "import core.worker\n"
        "from core.db import Base\n"
        "for table in Base.metadata.tables.values():\n"
        "    for fk in table.foreign_keys:\n"
        "        fk.column  # raises NoReferencedTableError if the target is unknown\n"
        "print(sorted(Base.metadata.tables))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO_ROOT, env=_env(), capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "'users'" in result.stdout


def test_worker_refuses_external_ai_without_opt_in(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "core.worker"],
        cwd=REPO_ROOT,
        env=_env(OPENBURO_AI_PROVIDER="anthropic", OPENBURO_STORAGE_DIR=str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2
    assert "OPENBURO_AI_ALLOW_EXTERNAL" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.fixture
def isolated_db(database_url: str) -> Iterator[tuple[str, Engine]]:
    """A schema of its own: the worker process commits, unlike the rolled-back test sessions."""
    admin = create_engine(database_url)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    url = make_url(database_url).update_query_dict({"options": f"-csearch_path={SCHEMA}"})
    url_text = url.render_as_string(hide_password=False)
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=_env(OPENBURO_DATABASE_URL=url_text),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert migrate.returncode == 0, migrate.stderr
    engine = create_engine(url)
    try:
        yield url_text, engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        admin.dispose()


def test_worker_process_end_to_end(isolated_db: tuple[str, Engine], tmp_path: Path) -> None:
    url, engine = isolated_db
    with Session(engine) as session:
        matter = add_matter(session, file_numbers={"esas": "2026/123"})
        matter_id = matter.id

    messages = {1: load_eml("tebligat.eml"), 2: load_eml("spam.eml")}
    with FakeImapServer(messages) as server:
        worker = subprocess.Popen(
            [sys.executable, "-m", "core.worker"],
            cwd=REPO_ROOT,
            env=_env(
                OPENBURO_DATABASE_URL=url,
                OPENBURO_STORAGE_DIR=str(tmp_path / "files"),
                OPENBURO_ENABLED_PACKS="tr",
                OPENBURO_IMAP_HOST="127.0.0.1",
                OPENBURO_IMAP_PORT=str(server.port),
                OPENBURO_IMAP_SSL="false",
                OPENBURO_IMAP_USER=USER,
                OPENBURO_IMAP_PASSWORD=PASSWORD,
                OPENBURO_IMAP_POLL_SECONDS="1",
                OPENBURO_WORKER_IDLE_SECONDS="0.2",
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.monotonic() + 30
            done: int | None = 0
            while time.monotonic() < deadline and worker.poll() is None:
                with Session(engine) as session:
                    done = session.scalar(
                        select(func.count())
                        .select_from(InboundItem)
                        .where(InboundItem.processed_at.is_not(None))
                    )
                if done == 2:
                    break
                time.sleep(0.3)
        finally:
            worker.send_signal(signal.SIGTERM)
            output, _ = worker.communicate(timeout=30)
    assert worker.returncode == 0, output
    assert done == 2, output
    assert "NoReferencedTableError" not in output and "failed" not in output

    with Session(engine) as session:
        items = {i.subject: i for i in session.scalars(select(InboundItem))}
        tebligat = items["Elektronik tebligat: 2026/123 Esas"]
        assert (tebligat.matter_id, tebligat.link_method) == (matter_id, LinkMethod.FILE_NUMBER)
        assert all(i.status is not InboundStatus.FAILED for i in items.values())
        cursor = session.get(MailboxCursor, "office-mailbox")
        assert cursor is not None and cursor.last_uid == 2
        actions = set(session.scalars(select(AuditEvent.action)))
        assert {"inbound.receive", "inbound.process", "inbound.link.auto"} <= actions
    # Logs carry no message content.
    assert "tebligat" not in output.lower() and "kampanya" not in output.lower()
