import uuid
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status

from core.api.deps import USER_HEADER, SessionDep, current_user
from core.audit.service import Actor
from core.users import service
from core.users.models import User, UserRole
from core.users.schemas import UserCreate, UserRead

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserRead])
def list_users(session: SessionDep) -> list[User]:
    return service.list_users(session)


@router.get("/{user_id}", response_model=UserRead)
def get_user(user_id: uuid.UUID, session: SessionDep) -> User:
    return service.get_user(session, user_id)


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    data: UserCreate,
    session: SessionDep,
    user_id: Annotated[uuid.UUID | None, Header(alias=USER_HEADER)] = None,
) -> User:
    if not service.any_users(session):
        # Bootstrap: the very first user is created by the system and must be an admin.
        if data.role is not UserRole.ADMIN:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "first user must be admin")
        return service.create_user(session, data, Actor.system())
    actor_user = current_user(session, user_id)
    if actor_user.role is not UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an admin can add users")
    return service.create_user(session, data, Actor.user(actor_user.id))
