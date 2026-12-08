import uuid

from fastapi import APIRouter, status

from core.api.deps import ActorDep, AdminDep, SessionDep
from core.auth import service as auth_service
from core.users import service
from core.users.models import User
from core.users.schemas import InitialPassword, UserCreate, UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserRead])
def list_users(session: SessionDep) -> list[User]:
    return service.list_users(session)


@router.get("/{user_id}", response_model=UserRead)
def get_user(user_id: uuid.UUID, session: SessionDep) -> User:
    return service.get_user(session, user_id)


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(data: UserCreate, session: SessionDep, admin: AdminDep, actor: ActorDep) -> User:
    """Admins only. The first user is created through /auth/setup."""
    return service.create_user(session, data, actor)


@router.patch("/{user_id}", response_model=UserRead)
def update_user(
    user_id: uuid.UUID, data: UserUpdate, session: SessionDep, admin: AdminDep, actor: ActorDep
) -> User:
    return service.update_user(session, user_id, data, actor)


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
def set_initial_password(
    user_id: uuid.UUID, data: InitialPassword, session: SessionDep, admin: AdminDep
) -> None:
    """A one-time password; the user must change it after logging in."""
    auth_service.set_initial_password(
        session, admin, service.get_user(session, user_id), data.password
    )


@router.post("/{user_id}/reset-2fa", status_code=status.HTTP_204_NO_CONTENT)
def reset_two_factor(user_id: uuid.UUID, session: SessionDep, admin: AdminDep) -> None:
    """For a lost phone: the user sets up two-factor login again at the next login."""
    auth_service.reset_two_factor(session, admin, service.get_user(session, user_id))
