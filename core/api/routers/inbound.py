import uuid
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status

from core.api.deps import ActorDep, AIProviderDep, PacksDep, PageDep, SessionDep, SettingsDep
from core.assistant import replies
from core.assistant.models import ReplyDraft
from core.assistant.schemas import ReplyDraftCreate, ReplyDraftRead
from core.channels.phone import notes
from core.channels.phone.notes import PhoneNoteCreate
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
    file: Annotated[UploadFile, File(description=".eml message, PDF document or audio recording")],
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


@router.get("/{item_id}/reply-drafts", response_model=list[ReplyDraftRead])
def list_reply_drafts(item_id: uuid.UUID, session: SessionDep) -> list[ReplyDraft]:
    service.get_item(session, item_id)
    return replies.drafts_for(session, item_id)


@router.post(
    "/{item_id}/reply-drafts", response_model=ReplyDraftRead, status_code=status.HTTP_201_CREATED
)
def create_reply_draft(
    item_id: uuid.UUID,
    data: ReplyDraftCreate,
    session: SessionDep,
    actor: ActorDep,
    provider: AIProviderDep,
    packs: PacksDep,
    settings: SettingsDep,
) -> ReplyDraft:
    """Ask the AI assistant for a reply draft. Nothing is sent. 503 if AI is off."""
    return replies.generate_draft(
        session,
        provider,
        packs,
        item_id,
        actor,
        instruction=data.instruction,
        language=data.language,
        redact=settings.ai_redact,
    )


@router.post("/phone-notes", response_model=InboundItemRead, status_code=status.HTTP_201_CREATED)
def create_phone_note(data: PhoneNoteCreate, session: SessionDep, actor: ActorDep) -> InboundItem:
    """A call written down by a person. It is processed like any other inbound item."""
    return notes.create_phone_note(session, data, actor)
