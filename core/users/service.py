import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.auth import crypto
from core.auth.service import PasswordPolicyError, revoke_all
from core.errors import ConflictError, NotFoundError
from core.schemas import changed_fields
from core.users.models import User
from core.users.schemas import UserCreate, UserUpdate


def get_user(session: Session, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("user", user_id)
    return user


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.name)))


def create_user(session: Session, data: UserCreate, actor: Actor) -> User:
    email = data.email.strip().lower() if data.email else None
    if email and session.scalar(select(User.id).where(User.email == email)):
        raise ConflictError("a user with this email already exists")
    user = User(name=data.name, email=email, role=data.role, is_admin=data.is_admin, is_active=True)
    if data.initial_password is not None:
        if not email:
            raise PasswordPolicyError("a user who logs in needs an e-mail address")
        problem = crypto.password_problem(data.initial_password)
        if problem:
            raise PasswordPolicyError(problem)
        user.password_hash = crypto.hash_password(data.initial_password)
        user.must_change_password = True
    session.add(user)
    session.flush()
    record(
        session,
        actor,
        "user.create",
        "user",
        user.id,
        {
            "role": user.role.value,
            "is_admin": user.is_admin,
            "can_log_in": bool(user.password_hash),
        },
    )
    session.commit()
    return user


def update_user(session: Session, user_id: uuid.UUID, data: UserUpdate, actor: Actor) -> User:
    user = get_user(session, user_id)
    changes = changed_fields(data)
    if changes.get("is_admin") is False and user.is_admin and _last_admin(session, user):
        raise ConflictError("the last active admin cannot lose admin rights")
    if changes.get("is_active") is False and user.is_admin and _last_admin(session, user):
        raise ConflictError("the last active admin cannot be deactivated")
    for field, value in changes.items():
        setattr(user, field, value)
    if changes.get("is_active") is False:
        revoke_all(session, user.id)
    record(session, actor, "user.update", "user", user.id, {"fields": sorted(changes)})
    session.commit()
    return user


def _last_admin(session: Session, user: User) -> bool:
    others = session.scalar(
        select(User.id).where(User.is_admin, User.is_active, User.id != user.id).limit(1)
    )
    return others is None
