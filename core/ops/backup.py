"""Encrypted backups of everything a firm would lose with its server, and restores.

    python -m core.ops.backup create             # one backup now
    python -m core.ops.backup verify FILE        # restore into a scratch database, compare
    python -m core.ops.backup restore FILE --yes # replace the database and files
    python -m core.ops.backup list
    python -m core.ops.backup daily              # the nightly loop (docker compose service)

A backup is one file, ``openburo-YYYYmmdd-HHMMSS.obk``, encrypted with
OPENBURO_BACKUP_PASSPHRASE (core/ops/crypto.py). It holds:
- the database (pg_dump, custom format);
- the stored documents;
- the HTTPS certificate authority and the .env file, when they are mounted;
- a manifest with the row count of every table.

A restore is judged by those counts, not by pg_restore's exit code: a pg_restore newer
than the server may warn about settings the server does not know.
"""

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.config import Settings, get_settings
from core.models import Base
from core.ops.crypto import BackupCryptoError, DecryptingReader, EncryptingWriter

log = logging.getLogger(__name__)

FORMAT = 1
SUFFIX = ".obk"
# Audit actions; the system status page reads the newest backup event.
AUDIT_OK = "system.backup"
AUDIT_FAILED = "system.backup.failed"
AUDIT_RESTORE = "system.restore"
NAME = "openburo-%Y%m%d-%H%M%S"


class BackupError(Exception):
    """A backup or restore failed. Messages never contain client data."""


@dataclass
class Manifest:
    format: int
    created_at: str
    revision: str | None
    tables: dict[str, int]
    files: int
    includes: list[str] = field(default_factory=list)


@dataclass
class CheckResult:
    ok: bool
    expected: dict[str, int]
    found: dict[str, int]
    pg_restore_warnings: bool = False

    @property
    def differences(self) -> dict[str, tuple[int, int | None]]:
        return {
            t: (n, self.found.get(t)) for t, n in self.expected.items() if self.found.get(t) != n
        }


# --- Database helpers ----------------------------------------------------------------------


def libpq_env(database_url: str, database: str | None = None) -> dict[str, str]:
    """Connection settings for pg_dump / pg_restore, passed by environment (the password
    never appears in a process list)."""
    url = make_url(database_url)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env |= {
        "PGHOST": url.host or "localhost",
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username or "",
        "PGPASSWORD": url.password or "",
        "PGDATABASE": database or url.database or "",
    }
    options = url.query.get("options")
    if isinstance(options, str):
        env["PGOPTIONS"] = options
    return env


def _engine(database_url: str, database: str | None = None) -> Engine:
    url = make_url(database_url)
    if database:
        url = url.set(database=database)
    return create_engine(url, hide_parameters=True)


def table_counts(engine: Engine) -> dict[str, int]:
    """Rows per table of OpenBüro's schema (the tables that exist)."""
    counts: dict[str, int] = {}
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": table.name}).scalar()
            if exists:
                counts[table.name] = conn.execute(
                    select(func.count()).select_from(table)
                ).scalar_one()
    return counts


def _revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        try:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:
            return None


def _run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=3600)


# --- Create ------------------------------------------------------------------------------


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(time.time())
    info.mode = 0o600
    tar.addfile(info, BytesIO(data))


def create_backup(settings: Settings, *, now: datetime | None = None) -> Path:
    """Write one encrypted backup into OPENBURO_BACKUP_DIR and return its path."""
    passphrase = settings.backup_passphrase.get_secret_value()
    target_dir = settings.backup_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    now = now or datetime.now(UTC)
    target = target_dir / (now.astimezone(ZoneInfo(settings.timezone)).strftime(NAME) + SUFFIX)
    partial = target.with_suffix(".partial")
    engine = _engine(settings.database_url)
    try:
        counts = table_counts(engine)
        revision = _revision(engine)
    finally:
        engine.dispose()

    with tempfile.TemporaryDirectory(prefix="openburo-backup-") as tmp:
        os.chmod(tmp, 0o700)
        dump = Path(tmp) / "db.dump"
        done = _run(
            ["pg_dump", "--format=custom", "--no-owner", f"--file={dump}"],
            libpq_env(settings.database_url),
        )
        if done.returncode != 0:
            raise BackupError(f"pg_dump failed (exit {done.returncode})")
        includes = ["database"]
        files = (
            [p for p in settings.storage_dir.rglob("*") if p.is_file()]
            if (settings.storage_dir.is_dir())
            else []
        )
        if files or settings.storage_dir.is_dir():
            includes.append("files")
        caddy = settings.backup_caddy_dir
        if caddy and caddy.is_dir():
            includes.append("caddy")
        env_file = settings.backup_env_file
        if env_file and env_file.is_file():
            includes.append("env")
        manifest = Manifest(FORMAT, now.isoformat(), revision, counts, len(files), includes)
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with (
                os.fdopen(fd, "wb") as out,
                EncryptingWriter(out, passphrase) as writer,
                tarfile.open(fileobj=writer, mode="w|") as tar,  # type: ignore[call-overload]
            ):
                _add_bytes(tar, "manifest.json", json.dumps(manifest.__dict__).encode())
                tar.add(dump, arcname="db.dump")
                for path in files:
                    tar.add(path, arcname=f"files/{path.relative_to(settings.storage_dir)}")
                if "caddy" in includes and caddy:
                    tar.add(caddy, arcname="caddy")
                if "env" in includes and env_file:
                    tar.add(env_file, arcname="env")
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    partial.replace(target)
    return target


# --- Read --------------------------------------------------------------------------------


def unpack(path: Path, passphrase: str, into: Path) -> Manifest:
    """Decrypt and extract a backup into ``into`` (refusing unsafe paths)."""
    try:
        with path.open("rb") as source:
            reader = DecryptingReader(source, passphrase)
            with tarfile.open(fileobj=reader, mode="r|") as tar:  # type: ignore[call-overload]
                tar.extractall(into, filter="data")
    except BackupCryptoError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise BackupError(f"the backup cannot be read: {type(exc).__name__}") from exc
    try:
        data: dict[str, Any] = json.loads((into / "manifest.json").read_text("utf-8"))
        manifest = Manifest(**data)
    except (OSError, ValueError, TypeError) as exc:
        raise BackupError("the backup has no valid manifest") from exc
    if manifest.format != FORMAT:
        raise BackupError(f"unknown backup format {manifest.format}")
    return manifest


def _restore_database(database_url: str, database: str, dump: Path) -> bool:
    """pg_restore into ``database``; True if pg_restore reported warnings."""
    done = _run(
        ["pg_restore", "--no-owner", "--clean", "--if-exists", f"--dbname={database}", str(dump)],
        libpq_env(database_url, database),
    )
    if done.returncode != 0:
        # Judged by the row counts afterwards; keep only the first line (no data).
        log.warning("pg_restore reported problems: %s", done.stderr.strip().splitlines()[:1])
    return done.returncode != 0


def verify_backup(settings: Settings, path: Path) -> CheckResult:
    """Restore the backup into a scratch database, compare row counts, drop it again.

    The live database and files are not touched."""
    passphrase = settings.backup_passphrase.get_secret_value()
    base = make_url(settings.database_url).database or "openburo"
    scratch = f"{base}_restore_check"
    admin = _engine(settings.database_url)
    with tempfile.TemporaryDirectory(prefix="openburo-verify-") as tmp:
        manifest = unpack(path, passphrase, Path(tmp))
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{scratch}"'))
        try:
            warnings = _restore_database(settings.database_url, scratch, Path(tmp) / "db.dump")
            check = _engine(settings.database_url, scratch)
            try:
                found = table_counts(check)
            finally:
                check.dispose()
        finally:
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
            admin.dispose()
    return CheckResult(found == manifest.tables, manifest.tables, found, warnings)


def restore_backup(settings: Settings, path: Path) -> CheckResult:
    """Replace the live database and documents with the backup's. Stop api and worker first.

    The CA is restored when OPENBURO_BACKUP_CADDY_DIR is mounted writable; the .env file
    is written next to the backup (``*.env``), never over the live one."""
    passphrase = settings.backup_passphrase.get_secret_value()
    database = make_url(settings.database_url).database or ""
    with tempfile.TemporaryDirectory(prefix="openburo-restore-") as tmp:
        root = Path(tmp)
        manifest = unpack(path, passphrase, root)
        warnings = _restore_database(settings.database_url, database, root / "db.dump")
        engine = _engine(settings.database_url)
        try:
            found = table_counts(engine)
        finally:
            engine.dispose()
        if "files" in manifest.includes:
            settings.storage_dir.mkdir(parents=True, exist_ok=True)
            for child in settings.storage_dir.iterdir():
                shutil.rmtree(child) if child.is_dir() else child.unlink()
            if (root / "files").is_dir():
                shutil.copytree(root / "files", settings.storage_dir, dirs_exist_ok=True)
        caddy = settings.backup_caddy_dir
        if "caddy" in manifest.includes and caddy and os.access(caddy, os.W_OK):
            shutil.copytree(root / "caddy", caddy, dirs_exist_ok=True)
        if "env" in manifest.includes:
            env_copy = path.with_suffix(".env")
            fd = os.open(env_copy, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write((root / "env").read_bytes())
    return CheckResult(found == manifest.tables, manifest.tables, found, warnings)


# --- Housekeeping ------------------------------------------------------------------------


def list_backups(settings: Settings) -> list[Path]:
    if not settings.backup_dir.is_dir():
        return []
    return sorted(settings.backup_dir.glob(f"openburo-*{SUFFIX}"))


def prune(settings: Settings) -> list[Path]:
    """Delete all but the newest OPENBURO_BACKUP_KEEP backups; returns the deleted ones."""
    backups = list_backups(settings)
    old = backups[: max(0, len(backups) - max(settings.backup_keep, 1))]
    for path in old:
        path.unlink(missing_ok=True)
    return old


def _audit(settings: Settings, action: str, detail: dict[str, object]) -> None:
    engine = _engine(settings.database_url)
    try:
        with Session(engine) as session:
            record(session, Actor.system(), action, "system", None, detail)
            session.commit()
    finally:
        engine.dispose()


def run_once(settings: Settings) -> Path | None:
    """One backup with its audit entry; failures are logged and audited, not raised."""
    started = time.monotonic()
    try:
        path = create_backup(settings)
    except (BackupError, BackupCryptoError, OSError, subprocess.SubprocessError) as exc:
        log.error("backup failed: %s", exc)
        _audit(settings, AUDIT_FAILED, {"error": type(exc).__name__})
        return None
    deleted = prune(settings)
    _audit(
        settings,
        AUDIT_OK,
        {
            "file": path.name,
            "bytes": path.stat().st_size,
            "seconds": round(time.monotonic() - started),
            "deleted_old": len(deleted),
        },
    )
    log.info("backup written: %s", path.name)
    return path


def next_run(settings: Settings, now: datetime) -> datetime:
    tz = ZoneInfo(settings.timezone)
    hour, minute = (int(p) for p in settings.backup_time.split(":"))
    local = now.astimezone(tz)
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate


def daily(settings: Settings) -> None:  # pragma: no cover - a loop for the compose service
    if len(settings.backup_passphrase.get_secret_value()) < 16:
        # Not a crash loop: wait, so the system status page can say what is missing.
        log.error("no backups: set OPENBURO_BACKUP_PASSPHRASE (16+ characters) in .env")
        while True:
            time.sleep(3600)
    while True:
        due = next_run(settings, datetime.now(UTC))
        log.info("next backup at %s", due.isoformat())
        time.sleep(max(1.0, (due - datetime.now(UTC)).total_seconds()))
        run_once(settings)


# --- CLI ---------------------------------------------------------------------------------


def _check_passphrase(settings: Settings) -> None:
    if len(settings.backup_passphrase.get_secret_value()) < 16:
        raise SystemExit(
            "OPENBURO_BACKUP_PASSPHRASE must be set (at least 16 characters):"
            " see docs/operations.md"
        )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m core.ops.backup")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create")
    sub.add_parser("list")
    sub.add_parser("daily")
    for name in ("verify", "restore"):
        cmd = sub.add_parser(name)
        cmd.add_argument("file", type=Path)
        if name == "restore":
            cmd.add_argument("--yes", action="store_true", help="really replace the live data")
    args = parser.parse_args(argv)
    settings = get_settings()
    if args.command == "list":
        for path in list_backups(settings):
            print(f"{path.name}  {path.stat().st_size / 1e6:.1f} MB")
        return 0
    if args.command == "daily":
        daily(settings)
        return 0
    _check_passphrase(settings)
    if args.command == "create":
        return 0 if run_once(settings) else 1
    try:
        if args.command == "verify":
            result = verify_backup(settings, args.file)
        else:
            if not args.yes:
                print("This replaces the database and the documents. Stop api and worker,")
                print("make a fresh backup, then run again with --yes.")
                return 2
            result = restore_backup(settings, args.file)
            _audit(settings, AUDIT_RESTORE, {"file": args.file.name, "ok": result.ok})
    except (BackupError, BackupCryptoError) as exc:
        print(f"FAILED: {exc}")
        return 1
    if result.ok:
        rows = sum(result.found.values())
        print(f"OK: {len(result.found)} tables, {rows} rows match the backup's manifest")
        return 0
    print("FAILED: row counts differ from the backup's manifest:")
    for table, (expected, found) in sorted(result.differences.items()):
        print(f"  {table}: expected {expected}, found {found}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
