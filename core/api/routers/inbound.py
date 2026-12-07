import uuid
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status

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


MAX_UPLOAD_BYTES = 25 * 1024 * 1024


@router.post("/upload", response_model=InboundItemRead, status_code=status.HTTP_201_CREATED)
def upload(
    request: Request,
    file: Annotated[UploadFile, File(description=".eml message or PDF document")],
    session: SessionDep,
    actor: ActorDep,
) -> InboundItem:
    """Take in a file by hand. It is queued and processed by the worker like any e-mail."""
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "file is larger than 25 MB")
    return service.upload(
        session,
        data,
        filename=file.filename,
        content_type=file.content_type,
        storage=request.app.state.storage,
        actor=actor,
    )


@router.get("/{item_id}", response_model=InboundItemRead)
def get_item(item_id: uuid.UUID, session: SessionDep) -> InboundItem:
    return service.get_item(session, item_id)


@router.patch("/{item_id}", response_model=InboundItemRead)
def update_item(
    item_id: uuid.UUID, data: InboundItemUpdate, session: SessionDep, actor: ActorDep
) -> InboundItem:
    return service.update_item(session, item_id, data, actor)


@router.post("/{item_id}/reprocess", response_model=InboundItemRead)
def reprocess(item_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> InboundItem:
    return service.reprocess_item(session, item_id, actor)


@router.post("/{item_id}/link/confirm", response_model=InboundItemRead)
def confirm_link(item_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> InboundItem:
    """Link the item to its suggested matter."""
    return service.confirm_link(session, item_id, actor)


@router.post("/{item_id}/link/reject", response_model=InboundItemRead)
def reject_link(item_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> InboundItem:
    """Reject the suggested matter, or undo an automatic link."""
    return service.reject_link(session, item_id, actor)
