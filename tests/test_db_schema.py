"""Migration and database-level guarantees."""

import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.audit.service import Actor, record
from core.models import Base
from core.users.models import User


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def _audit_event(db: Session) -> AuditEvent:
    event = record(db, Actor.system(), "test.event", "test", uuid.uuid4(), {"k": "v"})
    db.flush()
    return event


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'tampered' WHERE id = :id",
        "DELETE FROM audit_events WHERE id = :id",
        "TRUNCATE audit_events",
    ],
)
def test_audit_log_is_append_only(db: Session, statement: str) -> None:
    event = _audit_event(db)
    with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
        db.execute(text(statement), {"id": event.id})
    db.expire_all()
    assert db.get(AuditEvent, event.id) is not None
    assert db.get(AuditEvent, event.id).action == "test.event"  # type: ignore[union-attr]


def test_user_in_audit_log_cannot_be_deleted(db: Session, admin: User) -> None:
    record(db, Actor.user(admin.id), "test.event", "test", None)
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.delete(admin)
        db.flush()
