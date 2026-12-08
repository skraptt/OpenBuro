"""Test fixtures. DB tests need a disposable PostgreSQL database:

    OPENBURO_TEST_DATABASE_URL=postgresql+psycopg://user:pw@host:5432/openburo_test

The database is wiped and migrated once per run; every test runs inside a
transaction that is rolled back afterwards (service commits become savepoints).
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from core.api.app import create_app
from core.api.deps import CSRF_HEADER, SESSION_COOKIE
from core.audit.service import Actor
from core.auth.models import SessionStage
from core.auth.service import _open_session
from core.config import REPO_ROOT, Settings
from core.db import get_session
from core.packs.loader import LoadedPack, discover
from core.storage import FileStorage
from core.users.models import User, UserRole
from core.users.schemas import UserCreate
from core.users.service import create_user

TEST_DB_ENV = "OPENBURO_TEST_DATABASE_URL"
TEST_SECRET_KEY = "test-secret-key-not-for-production-0123456789"


def _alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get(TEST_DB_ENV)
    if not url:
        pytest.fail(f"{TEST_DB_ENV} is not set; database tests need a disposable PostgreSQL db")
    return url


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    eng = create_engine(database_url)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cfg = _alembic_config(database_url)
    # Exercise the migration both ways before using it.
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        database_url=database_url,
        packs_dir=REPO_ROOT / "packs",
        storage_dir=tmp_path / "files",
        secret_key=SecretStr(TEST_SECRET_KEY),
        cookie_secure=False,  # TestClient talks plain HTTP
    )


@pytest.fixture
def api(db: Session, settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    app.dependency_overrides[get_session] = lambda: db
    with TestClient(app) as client:
        yield client


def login_headers(db: Session, settings: Settings, user: User) -> dict[str, str]:
    """Request headers of a fully logged-in session (password and second factor done).

    The login flow itself is tested in tests/test_auth.py; other tests start here.
    """
    new = _open_session(db, settings, user, SessionStage.FULL, "testclient", "pytest")
    db.flush()
    return {"Cookie": f"{SESSION_COOKIE}={new.token}", CSRF_HEADER: new.session.csrf_token}


@pytest.fixture
def admin(db: Session) -> User:
    return create_user(
        db,
        UserCreate(
            name="Ayşe Test", email="admin@example.test", role=UserRole.STAFF, is_admin=True
        ),
        Actor.system(),
    )


@pytest.fixture
def lawyer(db: Session, admin: User) -> User:
    return create_user(
        db,
        UserCreate(name="Mehmet Örnek", email="lawyer@example.test", role=UserRole.LAWYER),
        Actor.user(admin.id),
    )


@pytest.fixture
def staff(db: Session, admin: User) -> User:
    return create_user(
        db,
        UserCreate(name="Elif Personel", email="staff@example.test", role=UserRole.STAFF),
        Actor.user(admin.id),
    )


@pytest.fixture
def as_lawyer(db: Session, settings: Settings, lawyer: User) -> dict[str, str]:
    return login_headers(db, settings, lawyer)


@pytest.fixture
def as_admin(db: Session, settings: Settings, admin: User) -> dict[str, str]:
    return login_headers(db, settings, admin)


@pytest.fixture
def as_staff(db: Session, settings: Settings, staff: User) -> dict[str, str]:
    return login_headers(db, settings, staff)


FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "email"


def load_eml(name: str) -> bytes:
    return (FIXTURES_DIR / name).read_bytes()


@pytest.fixture
def storage(tmp_path: Path) -> FileStorage:
    return FileStorage(tmp_path / "files")


@pytest.fixture(scope="session")
def packs() -> dict[str, LoadedPack]:
    return discover(REPO_ROOT / "packs")
