import uuid

from fastapi import APIRouter, status

from core.api.deps import ActorDep, PageDep, SessionDep
from core.inbound import service
from core.inbound.models import Classification, InboundItem, InboundStatus
from core.inbound.schemas import InboundItemCreate, InboundItemRead, InboundItemUpdate

router = APIRouter(prefix="/inbound", tags=["inbound"])


@router.get("", response_model=list[InboundItemRead])
def list_items(
    session: SessionDep,
    page: PageDep,
    status: InboundStatus | None = None,
    matter_id: uuid.UUID | None = None,
    classification: Classification | None = None,
) -> list[InboundItem]:
    return service.list_items(
        session,
        status=status,
        matter_id=matter_id,
        classification=classification,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=InboundItemRead, status_code=status.HTTP_201_CREATED)
def create_item(data: InboundItemCreate, session: SessionDep, actor: ActorDep) -> InboundItem:
    return service.create_item(session, data, actor)


@router.get("/{item_id}", response_model=InboundItemRead)
def get_item(item_id: uuid.UUID, session: SessionDep) -> InboundItem:
    return service.get_item(session, item_id)


@router.patch("/{item_id}", response_model=InboundItemRead)
def update_item(
    item_id: uuid.UUID, data: InboundItemUpdate, session: SessionDep, actor: ActorDep
) -> InboundItem:
    return service.update_item(session, item_id, data, actor)
