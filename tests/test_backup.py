"""Backups: encryption, create → verify → restore on a real database, status page."""

import io
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.audit.service import Actor, record
from core.config import REPO_ROOT, Settings, get_settings
from core.matters.models import Client
from core.ops import backup, crypto
from core.ops.crypto import BackupCryptoError, DecryptingReader, EncryptingWriter
from core.web.pages_admin import _backup_check
from tests.pipeline_helpers import add_client, add_matter

PASSPHRASE = "eine lange Passphrase für Tests"
DB = "openburo_backup_e2e"


# --- Encryption ----------------------------------------------------------------------------


def _encrypt(data: bytes, passphrase: str = PASSPHRASE) -> bytes:
    out = io.BytesIO()
    with EncryptingWriter(out, passphrase) as writer:
        for i in range(0, len(data), 7000):
            writer.write(data[i : i + 7000])
    return out.getvalue()


def _decrypt(blob: bytes, passphrase: str = PASSPHRASE) -> bytes:
    return DecryptingReader(io.BytesIO(blob), passphrase).read()


def test_round_trip_over_many_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crypto, "CHUNK", 4096)
    data = os.urandom(50_000)
    blob = _encrypt(data)
    assert _decrypt(blob) == data
    assert data[:100] not in blob
    assert _decrypt(_encrypt(b"")) == b""


@pytest.mark.parametrize(
    "damage",
    [
        lambda b: b[:-1],  # truncated
        lambda b: b + b"x",  # extended
        lambda b: b[:40] + bytes([b[40] ^ 1]) + b[41:],  # one bit changed
        lambda b: b[:-30],  # the last chunk cut off
    ],
)
def test_damaged_backups_are_refused(monkeypatch: pytest.MonkeyPatch, damage) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(crypto, "CHUNK", 4096)
    blob = _encrypt(os.urandom(10_000))
    with pytest.raises(BackupCryptoError):
        _decrypt(damage(blob))


def test_passphrase_rules() -> None:
    blob = _encrypt(b"secret")
    with pytest.raises(BackupCryptoError, match="wrong passphrase"):
        _decrypt(blob, "a different long passphrase")
    with pytest.raises(BackupCryptoError, match="at least 16"):
        _encrypt(b"x", "short")
    with pytest.raises(BackupCryptoError, match="not an OpenBüro backup"):
        _decrypt(b"PK\x03\x04 zip file")


# --- End to end on a real database ---------------------------------------------------------

# CI sets OPENBURO_REQUIRE_PG_TOOLS so that these tests fail instead of skipping there.
needs_pg_tools = pytest.mark.skipif(
    not (shutil.which("pg_dump") and shutil.which("pg_restore"))
    and not os.environ.get("OPENBURO_REQUIRE_PG_TOOLS"),
    reason="pg_dump / pg_restore not installed",
)


@pytest.fixture
def e2e(database_url: str, tmp_path: Path) -> Iterator[Settings]:
    admin = create_engine(database_url)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{DB}"'))
    url = make_url(database_url).set(database=DB).render_as_string(hide_password=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENBURO_")}
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env | {"OPENBURO_DATABASE_URL": url},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert migrate.returncode == 0, migrate.stderr
    (tmp_path / "caddy" / "pki").mkdir(parents=True)
    (tmp_path / "caddy" / "pki" / "root.key").write_text("synthetic CA key")
    (tmp_path / ".env").write_text("OPENBURO_SECRET_KEY=synthetic\n")
    settings = Settings(
        database_url=url,
        storage_dir=tmp_path / "files",
        backup_dir=tmp_path / "backups",
        backup_passphrase=SecretStr(PASSPHRASE),
        backup_keep=2,
        backup_caddy_dir=tmp_path / "caddy",
        backup_env_file=tmp_path / ".env",
    )
    try:
        yield settings
    finally:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
            conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}_restore_check" WITH (FORCE)'))
        admin.dispose()


@needs_pg_tools
def test_create_verify_restore(e2e: Settings) -> None:
    engine = create_engine(e2e.database_url)
    with Session(engine) as db:
        client = add_client(db, name="Sentetik Müvekkil")
        add_matter(db, client, file_numbers={"esas": "2026/123"})
        db.commit()
    (e2e.storage_dir / "ab").mkdir(parents=True)
    (e2e.storage_dir / "ab" / "doc.pdf").write_bytes(b"%PDF-1.7 synthetic")

    path = backup.run_once(e2e)
    assert path is not None and path.suffix == ".obk"
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert b"Sentetik" not in path.read_bytes() and b"synthetic CA key" not in path.read_bytes()

    result = backup.verify_backup(e2e, path)
    assert result.ok, result.differences
    assert result.expected["clients"] == 1 and result.expected["matters"] == 1

    # Disaster: rows and files gone, CA damaged.
    with Session(engine) as db:
        db.execute(text("DELETE FROM matters"))
        db.execute(delete(Client))
        db.commit()
    shutil.rmtree(e2e.storage_dir)
    (e2e.storage_dir).mkdir()
    (e2e.storage_dir / "stray.bin").write_bytes(b"x")
    assert e2e.backup_caddy_dir is not None
    (e2e.backup_caddy_dir / "pki" / "root.key").write_text("broken")

    restored = backup.restore_backup(e2e, path)
    assert restored.ok, restored.differences
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Client)) == 1
        assert db.scalar(select(Client.name)) == "Sentetik Müvekkil"
    assert (e2e.storage_dir / "ab" / "doc.pdf").read_bytes() == b"%PDF-1.7 synthetic"
    assert not (e2e.storage_dir / "stray.bin").exists()  # exactly the backup's files
    assert (e2e.backup_caddy_dir / "pki" / "root.key").read_text() == "synthetic CA key"
    env_copy = path.with_suffix(".env")
    assert env_copy.read_text() == "OPENBURO_SECRET_KEY=synthetic\n"
    assert oct(env_copy.stat().st_mode & 0o777) == "0o600"
    engine.dispose()


@needs_pg_tools
def test_wrong_passphrase_and_retention(e2e: Settings) -> None:
    first = backup.create_backup(e2e, now=datetime(2026, 12, 1, 1, 0, tzinfo=UTC))
    other = e2e.model_copy(update={"backup_passphrase": SecretStr("another long passphrase!")})
    with pytest.raises(BackupCryptoError):
        backup.verify_backup(other, first)
    for day in (2, 3):
        backup.create_backup(e2e, now=datetime(2026, 12, day, 1, 0, tzinfo=UTC))
    deleted = backup.prune(e2e)
    assert deleted == [first]
    assert [p.name for p in backup.list_backups(e2e)] == [
        "openburo-20261202-040000.obk",
        "openburo-20261203-040000.obk",  # Istanbul time
    ]


def test_failure_is_audited_without_content(e2e: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")  # no pg_dump
    assert backup.run_once(e2e) is None
    engine = create_engine(e2e.database_url)
    with Session(engine) as db:
        event = db.scalars(
            select(AuditEvent).where(AuditEvent.action == "system.backup.failed")
        ).one()
        assert set(event.detail) == {"error"}
    engine.dispose()


def test_next_run_is_in_local_time() -> None:
    settings = Settings(backup_time="02:30", timezone="Europe/Istanbul")
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)  # 03:00 in Istanbul: tonight's is past
    assert backup.next_run(settings, now) == datetime(2026, 12, 9, 23, 30, tzinfo=UTC)
    early = datetime(2026, 12, 8, 22, 0, tzinfo=UTC)  # 01:00 in Istanbul
    assert backup.next_run(settings, early) == datetime(2026, 12, 8, 23, 30, tzinfo=UTC)


def test_cli_refuses_restore_without_yes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENBURO_BACKUP_PASSPHRASE", PASSPHRASE)
    get_settings.cache_clear()
    try:
        assert backup.main(["restore", "/nonexistent.obk"]) == 2
    finally:
        get_settings.cache_clear()
    assert "--yes" in capsys.readouterr().out


# --- System status -------------------------------------------------------------------------


def test_status_page(api: TestClient, db: Session, as_admin: dict[str, str]) -> None:
    assert "Henüz yedek yok" in api.get("/admin/system", headers=as_admin).text
    record(
        db,
        Actor.system(),
        "system.backup",
        "system",
        None,
        {"file": "openburo-x.obk", "bytes": 2_500_000},
    )
    db.flush()
    page = api.get("/admin/system", headers=as_admin).text
    assert "Son yedek" in page and "2.5 MB" in page and "26 saatten eski" not in page
    # The audit log is append-only, so staleness is checked by moving "now".
    later = datetime.now(UTC) + timedelta(hours=30)
    fmt = SimpleNamespace(datetime=lambda d: d.isoformat())
    check = _backup_check(db, Settings(), later, fmt)
    assert (check.level, check.note) == ("warning", "system.note.backup_stale")
    # One test transaction shares one now(): the failure gets a later time explicitly.
    db.add(
        AuditEvent(
            actor_kind=Actor.system().kind,
            action="system.backup.failed",
            entity_type="system",
            detail={"error": "BackupError"},
            created_at=datetime.now(UTC) + timedelta(minutes=1),
        )
    )
    db.flush()
    assert "BAŞARISIZ" in api.get("/admin/system", headers=as_admin).text
