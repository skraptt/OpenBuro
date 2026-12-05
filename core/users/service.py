import uuid

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.errors import ConflictError, NotFoundError
from core.users.models import User
from core.users.schemas import UserCreate


def any_users(session: Session) -> bool:
    return bool(session.scalar(select(exists().where(User.id.isnot(None)))))


def get_user(session: Session, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("user", user_id)
    return user


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.name)))


def create_user(session: Session, data: UserCreate, actor: Actor) -> User:
    if data.email and session.scalar(select(User.id).where(User.email == data.email)):
        raise ConflictError("a user with this email already exists")
    user = User(**data.model_dump())
    session.add(user)
    session.flush()
    record(session, actor, "user.create", "user", user.id, {"role": user.role.value})
    session.commit()
    return user
