import uuid

from fastapi import APIRouter, status

from core.api.deps import ActorDep, PageDep, SessionDep
from core.matters import service
from core.matters.models import Client, Matter, MatterStatus
from core.matters.schemas import (
    ClientCreate,
    ClientRead,
    ClientUpdate,
    MatterCreate,
    MatterRead,
    MatterUpdate,
)

clients = APIRouter(prefix="/clients", tags=["clients"])
matters = APIRouter(prefix="/matters", tags=["matters"])


@clients.get("", response_model=list[ClientRead])
def list_clients(session: SessionDep, page: PageDep, q: str | None = None) -> list[Client]:
    return service.list_clients(session, q=q, limit=page.limit, offset=page.offset)


@clients.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(data: ClientCreate, session: SessionDep, actor: ActorDep) -> Client:
    return service.create_client(session, data, actor)


@clients.get("/{client_id}", response_model=ClientRead)
def get_client(client_id: uuid.UUID, session: SessionDep) -> Client:
    return service.get_client(session, client_id)


@clients.patch("/{client_id}", response_model=ClientRead)
def update_client(
    client_id: uuid.UUID, data: ClientUpdate, session: SessionDep, actor: ActorDep
) -> Client:
    return service.update_client(session, client_id, data, actor)


@matters.get("", response_model=list[MatterRead])
def list_matters(
    session: SessionDep,
    page: PageDep,
    client_id: uuid.UUID | None = None,
    status: MatterStatus | None = None,
) -> list[Matter]:
    return service.list_matters(
        session, client_id=client_id, status=status, limit=page.limit, offset=page.offset
    )


@matters.post("", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_matter(data: MatterCreate, session: SessionDep, actor: ActorDep) -> Matter:
    return service.create_matter(session, data, actor)


@matters.get("/{matter_id}", response_model=MatterRead)
def get_matter(matter_id: uuid.UUID, session: SessionDep) -> Matter:
    return service.get_matter(session, matter_id)


@matters.patch("/{matter_id}", response_model=MatterRead)
def update_matter(
    matter_id: uuid.UUID, data: MatterUpdate, session: SessionDep, actor: ActorDep
) -> Matter:
    return service.update_matter(session, matter_id, data, actor)
