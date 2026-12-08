"""Login: first-run setup, password, mandatory two-factor, sessions, roles."""

from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.api.app import create_app
from core.audit.models import AuditEvent
from core.auth import crypto
from core.auth.models import AuthSession
from core.config import Settings
from core.db import get_session
from core.users.models import User, UserRole
from tests.conftest import TEST_SECRET_KEY

PASSWORD = "uzun-ve-guvenli-bir-parola"


def _csrf(api: TestClient) -> dict[str, str]:
    token = api.get("/auth/state").json()["csrf_token"]
    return {"X-CSRF-Token": token}


def _user_with_2fa(db: Session, email: str = "avukat@example.test") -> tuple[User, str]:
    secret = crypto.new_totp_secret()
    user = User(
        name="Deneme Avukat",
        email=email,
        role=UserRole.LAWYER,
        password_hash=crypto.hash_password(PASSWORD),
        totp_secret_enc=crypto.SecretBox(TEST_SECRET_KEY).encrypt(secret),
        totp_enabled=True,
    )
    db.add(user)
    db.flush()
    return user, secret


def _login(api: TestClient, email: str, secret: str) -> None:
    assert api.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    code = pyotp.TOTP(secret).now()
    resp = api.post("/auth/totp", json={"code": code}, headers=_csrf(api))
    assert resp.status_code == 200, resp.text


# --- First run ---------------------------------------------------------------------------


def test_first_run_setup_and_enrolment(api: TestClient, db: Session) -> None:
    assert api.get("/auth/state").json() == {
        "setup_needed": True,
        "stage": None,
        "csrf_token": None,
        "user": None,
    }
    body = {"name": "İlk Avukat", "email": "Ilk@Example.test", "password": "kısa"}
    assert api.post("/auth/setup", json=body).status_code == 422
    body["password"] = PASSWORD
    resp = api.post("/auth/setup", json=body)
    assert resp.status_code == 201
    state = resp.json()
    assert state["stage"] == "enrol"
    assert state["user"]["is_admin"] is True and state["user"]["role"] == "lawyer"
    assert state["user"]["email"] == "ilk@example.test"
    cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie

    # Nothing but the login flow until two-factor login is set up.
    assert api.get("/inbound").status_code == 401
    headers = {"X-CSRF-Token": state["csrf_token"]}
    start = api.post("/auth/enrol/start", headers=headers).json()
    assert start["uri"].startswith("otpauth://totp/") and "<svg" in start["qr_svg"]
    code = pyotp.TOTP(start["secret"]).now()
    resp = api.post("/auth/enrol/confirm", json={"code": code}, headers=headers)
    assert resp.status_code == 200, resp.text
    codes = resp.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    assert api.get("/auth/state").json()["stage"] == "full"
    assert api.get("/inbound").status_code == 200

    # The secret is stored encrypted, not in clear.
    user = db.scalar(select(User).where(User.email == "ilk@example.test"))
    assert user is not None and user.totp_secret_enc and start["secret"] not in user.totp_secret_enc
    assert user.password_hash is not None and user.password_hash.startswith("$argon2")
    # Setup cannot run twice.
    assert api.post("/auth/setup", json=body).status_code == 409


def test_wrong_enrolment_code(api: TestClient) -> None:
    body = {"name": "İlk", "email": "ilk@example.test", "password": PASSWORD}
    headers = {"X-CSRF-Token": api.post("/auth/setup", json=body).json()["csrf_token"]}
    start = api.post("/auth/enrol/start", headers=headers).json()
    good = pyotp.TOTP(start["secret"]).now()
    wrong = f"{(int(good) + 1) % 1_000_000:06d}"
    assert api.post("/auth/enrol/confirm", json={"code": wrong}, headers=headers).status_code == 401
    assert api.get("/auth/state").json()["stage"] == "enrol"


# --- Password and second factor ----------------------------------------------------------


def test_login_with_totp(api: TestClient, db: Session) -> None:
    user, secret = _user_with_2fa(db)
    resp = api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert resp.json()["stage"] == "password"
    assert api.get("/inbound").status_code == 401  # second factor still missing
    code = pyotp.TOTP(secret).now()
    assert api.post("/auth/totp", json={"code": code}, headers=_csrf(api)).status_code == 200
    assert api.get("/inbound").status_code == 200
    actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == user.id)))
    assert {"auth.password_ok", "auth.login"} <= actions


def test_a_totp_code_works_only_once(api: TestClient, db: Session) -> None:
    user, secret = _user_with_2fa(db)
    code = pyotp.TOTP(secret).now()
    api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert api.post("/auth/totp", json={"code": code}, headers=_csrf(api)).status_code == 200
    api.cookies.clear()
    api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert api.post("/auth/totp", json={"code": code}, headers=_csrf(api)).status_code == 401


def test_wrong_password_and_unknown_email_look_the_same(api: TestClient, db: Session) -> None:
    user, _ = _user_with_2fa(db)
    wrong = api.post("/auth/login", json={"email": user.email, "password": "yanlis-parola-123"})
    unknown = api.post("/auth/login", json={"email": "kimse@example.test", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_account_locks_after_repeated_failures(
    api: TestClient, db: Session, settings: Settings
) -> None:
    user, _ = _user_with_2fa(db)
    for _ in range(settings.login_max_failures):
        api.post("/auth/login", json={"email": user.email, "password": "yanlis-parola-123"})
    resp = api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert resp.status_code == 429
    user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert (
        api.post("/auth/login", json={"email": user.email, "password": PASSWORD}).status_code == 200
    )


def test_recovery_code_works_once(api: TestClient, db: Session) -> None:
    body = {"name": "İlk", "email": "ilk@example.test", "password": PASSWORD}
    headers = {"X-CSRF-Token": api.post("/auth/setup", json=body).json()["csrf_token"]}
    secret = api.post("/auth/enrol/start", headers=headers).json()["secret"]
    codes = api.post(
        "/auth/enrol/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=headers
    ).json()["recovery_codes"]
    for expected in (200, 401):
        api.cookies.clear()
        api.post("/auth/login", json={"email": "ilk@example.test", "password": PASSWORD})
        resp = api.post("/auth/recovery", json={"code": codes[0].upper()}, headers=_csrf(api))
        assert resp.status_code == expected


def test_ip_rate_limit(db: Session, settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"login_ip_limit": 3}))
    app.dependency_overrides[get_session] = lambda: db
    with TestClient(app) as api:
        codes = [
            api.post("/auth/login", json={"email": "x@example.test", "password": "y"}).status_code
            for _ in range(4)
        ]
    assert codes == [401, 401, 401, 429]


# --- Sessions -------------------------------------------------------------------------------


def _only_session(db: Session, user: User) -> AuthSession:
    [auth] = db.scalars(select(AuthSession).where(AuthSession.user_id == user.id))
    return auth


def test_idle_and_absolute_expiry(api: TestClient, db: Session, settings: Settings) -> None:
    user, secret = _user_with_2fa(db)
    _login(api, user.email or "", secret)
    auth = _only_session(db, user)
    auth.last_seen_at = datetime.now(UTC) - timedelta(minutes=settings.session_idle_minutes + 1)
    db.flush()
    assert api.get("/inbound").status_code == 401
    auth.last_seen_at = datetime.now(UTC)
    auth.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert api.get("/inbound").status_code == 401


def test_logout_revokes_the_session(api: TestClient, db: Session) -> None:
    user, secret = _user_with_2fa(db)
    _login(api, user.email or "", secret)
    cookie = api.cookies.get("openburo_session")
    assert api.post("/auth/logout", headers=_csrf(api)).status_code == 204
    api.cookies.set("openburo_session", cookie or "")
    assert api.get("/inbound").status_code == 401
    assert _only_session(db, user).revoked_at is not None


def test_initial_password_must_be_changed(
    api: TestClient, db: Session, as_admin: dict[str, str]
) -> None:
    body = {
        "name": "Yeni Avukat",
        "email": "yeni@example.test",
        "role": "lawyer",
        "initial_password": "tek-seferlik-parola-1",
    }
    created = api.post("/users", json=body, headers=as_admin).json()
    user = db.get(User, created["id"])
    assert user is not None
    secret = crypto.new_totp_secret()
    user.totp_secret_enc = crypto.SecretBox(TEST_SECRET_KEY).encrypt(secret)
    user.totp_enabled = True
    db.flush()

    api.post(
        "/auth/login", json={"email": "yeni@example.test", "password": body["initial_password"]}
    )
    api.post("/auth/totp", json={"code": pyotp.TOTP(secret).now()}, headers=_csrf(api))
    assert api.get("/inbound").status_code == 403  # change the password first
    change = {"current": body["initial_password"], "new": "kisa"}
    assert api.post("/auth/password", json=change, headers=_csrf(api)).status_code == 422
    change["new"] = PASSWORD
    assert api.post("/auth/password", json=change, headers=_csrf(api)).status_code == 204
    assert api.get("/inbound").status_code == 200


def test_admin_resets_two_factor(api: TestClient, db: Session, as_admin: dict[str, str]) -> None:
    user, secret = _user_with_2fa(db)
    other = TestClient(api.app)
    _login(other, user.email or "", secret)
    assert other.get("/inbound").status_code == 200
    assert api.post(f"/users/{user.id}/reset-2fa", headers=as_admin).status_code == 204
    assert other.get("/inbound").status_code == 401  # sessions revoked
    state = api.post("/auth/login", json={"email": user.email, "password": PASSWORD}).json()
    assert state["stage"] == "enrol"


def test_app_refuses_to_start_without_a_secret_key(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"secret_key": SecretStr("")}))
    with pytest.raises(crypto.SecretKeyMissingError), TestClient(app):
        pass


def test_secret_box_needs_the_right_key() -> None:
    sealed = crypto.SecretBox(TEST_SECRET_KEY).encrypt("JBSWY3DPEHPK3PXP")
    assert crypto.SecretBox(TEST_SECRET_KEY).decrypt(sealed) == "JBSWY3DPEHPK3PXP"
    assert crypto.SecretBox("another-key-that-is-long-enough-0123456789").decrypt(sealed) is None


# --- Roles ----------------------------------------------------------------------------------


DEADLINE = {"title": "Cevap süresi", "due_date": "2027-02-01"}


def test_staff_can_only_propose_deadlines(
    api: TestClient, as_staff: dict[str, str], as_lawyer: dict[str, str]
) -> None:
    # Staff asked for an approved deadline: it is created as a proposal anyway.
    created = api.post("/deadlines", json=DEADLINE, headers=as_staff).json()
    assert created["status"] == "proposed"
    rid = created["id"]
    assert api.post(f"/deadlines/{rid}/approve", headers=as_staff).status_code == 403
    patch = {"due_date": "2027-02-02"}
    assert api.patch(f"/deadlines/{rid}", json=patch, headers=as_staff).status_code == 403
    assert api.post(f"/deadlines/{rid}/approve", headers=as_lawyer).status_code == 200

    rule = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-12-07"}
    from_rule = api.post("/deadlines/from-rule", json=rule, headers=as_staff).json()
    assert from_rule["status"] == "proposed"
    direct = api.post("/deadlines", json=DEADLINE, headers=as_lawyer).json()
    assert direct["status"] == "approved"


def test_staff_may_decide_tasks(api: TestClient, as_staff: dict[str, str]) -> None:
    task = api.post("/tasks", json={"title": "Ara", "propose": True}, headers=as_staff).json()
    assert api.post(f"/tasks/{task['id']}/approve", headers=as_staff).status_code == 200
