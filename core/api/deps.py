"""Shared FastAPI dependencies.

M1 has NO authentication. The ``X-OpenBuro-User`` header only tells the audit
log which user performed a change; it is not a security boundary. Until login
arrives (M4), the API must only be reachable from the firm's own machine
(docker-compose binds it to 127.0.0.1).
"""

import uuid
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.db import get_session
from core.packs.loader import LoadedPack
from core.users.models import User

USER_HEADER = "X-OpenBuro-User"

SessionDep = Annotated[Session, Depends(get_session)]


def current_user(
    session: SessionDep,
    user_id: Annotated[uuid.UUID | None, Header(alias=USER_HEADER)] = None,
) -> User:
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"missing {USER_HEADER} header")
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or inactive user")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def current_actor(user: CurrentUser) -> Actor:
    return Actor.user(user.id)


ActorDep = Annotated[Actor, Depends(current_actor)]


class Page:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


PageDep = Annotated[Page, Depends()]


def get_packs(request: Request) -> dict[str, LoadedPack]:
    packs: dict[str, LoadedPack] = request.app.state.packs
    return packs


PacksDep = Annotated[dict[str, LoadedPack], Depends(get_packs)]
