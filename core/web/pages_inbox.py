"""Inbox: the list of inbound items and one item with its attachments and links."""

import uuid
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.api.deps import CsrfDep
from core.api.routers.inbound import MAX_UPLOAD_BYTES
from core.assistant import replies
from core.audit.service import Actor, record
from core.channels.phone import notes
from core.deadlines.models import Deadline
from core.errors import AIUnavailableError, ConflictError, NotFoundError, UnsupportedMediaError
from core.inbound import service
from core.inbound.extract import is_pdf
from core.inbound.models import InboundItem, InboundStatus
from core.inbound.schemas import InboundItemUpdate
from core.matters.models import Client, Matter, MatterStatus
from core.packs.loader import LoadedPack
from core.proposals import ProposalStatus
from core.storage import FileStorage, StorageError
from core.tasks.models import Task
from core.web.context import Page, PageContext, redirect

router = APIRouter(include_in_schema=False)

PAGE_SIZE = 50
UPLOAD_ERRORS = frozenset({"too_large", "type", "duplicate"})
# Tabs of the inbox. "open" is everything a person may still have to look at.
TABS: dict[str, tuple[InboundStatus, ...]] = {
    "open": (
        InboundStatus.NEW,
        InboundStatus.CLASSIFIED,
        InboundStatus.LINKED,
        InboundStatus.ACTIONED,
        InboundStatus.FAILED,
    ),
    "new": (InboundStatus.NEW,),
    "classified": (InboundStatus.CLASSIFIED,),
    "linked": (InboundStatus.LINKED,),
    "failed": (InboundStatus.FAILED,),
    "archived": (InboundStatus.ARCHIVED,),
}


def _actor(page: PageContext) -> Actor:
    assert page.user is not None
    return Actor.user(page.user.id, role=page.user.role.value)


def _counts(session: Session) -> dict[str, int]:
    by_status = dict(
        session.execute(select(InboundItem.status, func.count()).group_by(InboundItem.status)).all()
    )
    return {tab: sum(by_status.get(s, 0) for s in statuses) for tab, statuses in TABS.items()}


def _proposed_deadlines(session: Session, item_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not item_ids:
        return {}
    stmt = (
        select(Deadline.inbound_item_id, func.count())
        .where(Deadline.inbound_item_id.in_(item_ids), Deadline.status == ProposalStatus.PROPOSED)
        .group_by(Deadline.inbound_item_id)
    )
    return {item_id: n for item_id, n in session.execute(stmt) if item_id}


def _matter_titles(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(session.execute(select(Matter.id, Matter.title).where(Matter.id.in_(ids))).all())


@router.get("/inbox/calls/new")
def new_call(page: Page, matter_id: uuid.UUID | None = None) -> Response:
    """Form for a phone call written down by a person."""
    now = datetime.now(ZoneInfo(page.settings.timezone))
    return page.render(
        "inbox/call_form.html",
        v={"called_at": f"{now:%Y-%m-%dT%H:%M}", "matter_id": str(matter_id or "")},
        open_matters=_open_matters(page.session),
        error=None,
    )


@router.post("/inbox/calls/new")
def create_call(
    page: Page,
    _: CsrfDep,
    note: Annotated[str, Form(max_length=20_000)] = "",
    caller_name: Annotated[str, Form(max_length=200)] = "",
    phone: Annotated[str, Form(max_length=50)] = "",
    called_at: Annotated[str, Form(max_length=20)] = "",
    subject: Annotated[str, Form(max_length=300)] = "",
    callback: Annotated[bool, Form()] = False,
    urgent: Annotated[bool, Form()] = False,
    matter_id: Annotated[str, Form(max_length=40)] = "",
) -> Response:
    shown = {
        "note": note,
        "caller_name": caller_name,
        "phone": phone,
        "called_at": called_at,
        "subject": subject,
        "callback": callback,
        "urgent": urgent,
        "matter_id": matter_id,
    }
    tz = ZoneInfo(page.settings.timezone)
    error: tuple[str, dict[str, str]] | None = None
    when: datetime | None = None
    matter: uuid.UUID | None = None
    try:
        when = datetime.fromisoformat(called_at).replace(tzinfo=tz) if called_at else None
    except ValueError:
        error = ("call.error.time", {})
    try:
        matter = uuid.UUID(matter_id) if matter_id else None
    except ValueError:
        error = ("call.error.matter", {})
    if not note.strip():
        error = ("call.error.note", {})
    if error or when is None:
        return page.render(
            "inbox/call_form.html",
            status_code=422,
            v=shown,
            open_matters=_open_matters(page.session),
            error=error or ("call.error.time", {}),
        )
    who = notes.sender_of(
        notes.PhoneNoteCreate(caller_name=caller_name, phone=phone, called_at=when, note=note)
    )
    item = notes.create_phone_note(
        page.session,
        notes.PhoneNoteCreate(
            caller_name=caller_name,
            phone=phone,
            called_at=when,
            subject=subject,
            note=note,
            callback=callback,
            urgent=urgent,
            matter_id=matter,
        ),
        _actor(page),
        callback_title=page.t("call.callback_task", who=who or page.t("call.unknown_caller")),
    )
    return redirect(page.request, f"/inbox/{item.id}?done=call_saved")


def _open_matters(session: Session) -> list[Any]:
    return list(
        session.execute(
            select(Matter.id, Matter.title, Client.name)
            .join(Client, Client.id == Matter.client_id)
            .where(Matter.status == MatterStatus.OPEN)
            .order_by(Matter.title)
            .limit(500)
        ).all()
    )


@router.post("/inbox/upload")
def upload_file(
    page: Page,
    _: CsrfDep,
    file: Annotated[UploadFile, File()],
) -> Response:
    """An .eml message, a PDF or a recording (e.g. a voicemail), added by hand."""
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return redirect(page.request, "/inbox?upload_error=too_large")
    try:
        item = service.upload(
            page.session,
            data,
            filename=file.filename,
            content_type=file.content_type,
            storage=page.request.app.state.storage,
            actor=_actor(page),
        )
    except UnsupportedMediaError:
        return redirect(page.request, "/inbox?upload_error=type")
    except ConflictError:
        return redirect(page.request, "/inbox?upload_error=duplicate")
    return redirect(page.request, f"/inbox/{item.id}?done=uploaded")


@router.get("/")
def home(page: Page) -> Response:
    return redirect(page.request, "/inbox")


@router.get("/inbox")
def inbox(
    page: Page,
    tab: Annotated[str, Query(max_length=20)] = "open",
    offset: Annotated[int, Query(ge=0)] = 0,
    upload_error: Annotated[str | None, Query(max_length=20)] = None,
) -> Response:
    statuses = TABS.get(tab, TABS["open"])
    stmt = (
        select(InboundItem)
        .where(InboundItem.status.in_(statuses))
        .order_by(InboundItem.received_at.desc(), InboundItem.id)
        .offset(offset)
        .limit(PAGE_SIZE + 1)
    )
    rows = list(page.session.scalars(stmt))
    has_more = len(rows) > PAGE_SIZE
    items = rows[:PAGE_SIZE]
    context: dict[str, Any] = {
        "tab": tab if tab in TABS else "open",
        "tabs": list(TABS),
        "counts": _counts(page.session),
        "items": items,
        "offset": offset,
        "page_size": PAGE_SIZE,
        "has_more": has_more,
        "upload_error": upload_error if upload_error in UPLOAD_ERRORS else None,
        "deadline_counts": _proposed_deadlines(page.session, [i.id for i in items]),
        "matters": _matter_titles(
            page.session,
            {m for i in items for m in (i.matter_id, i.suggested_matter_id) if m},
        ),
    }
    # HTMX swaps only the list when a tab or the next page is clicked.
    template = "inbox/_list.html" if page.request.headers.get("HX-Request") else "inbox/list.html"
    return page.render(template, **context)


def _item(page: PageContext, item_id: uuid.UUID) -> InboundItem:
    return service.get_item(page.session, item_id)


AI_ERRORS = frozenset({"off", "refused", "failed", "knowledge"})


@router.get("/inbox/{item_id}")
def item_detail(
    page: Page,
    item_id: uuid.UUID,
    done: str | None = None,
    ai_error: Annotated[str | None, Query(max_length=20)] = None,
) -> Response:
    item = _item(page, item_id)
    session = page.session
    open_matters = session.execute(
        select(Matter.id, Matter.title, Client.name)
        .join(Client, Client.id == Matter.client_id)
        .where(Matter.status == MatterStatus.OPEN)
        .order_by(Matter.title)
        .limit(500)
    ).all()
    return page.render(
        "inbox/detail.html",
        item=item,
        matter=session.get(Matter, item.matter_id) if item.matter_id else None,
        suggested=session.get(Matter, item.suggested_matter_id)
        if item.suggested_matter_id
        else None,
        open_matters=open_matters,
        tasks=list(session.scalars(select(Task).where(Task.inbound_item_id == item.id))),
        deadlines=list(
            session.scalars(
                select(Deadline)
                .where(Deadline.inbound_item_id == item.id)
                .order_by(Deadline.due_date)
            )
        ),
        hints=item.extracted.get("pack_hints", {}),
        done=done,
        drafts=replies.drafts_for(session, item.id),
        transcription_on=page.settings.transcribe_enabled,
        draft_languages=replies.DRAFT_LANGUAGES,
        ai_on=page.request.app.state.ai_provider is not None,
        ai_error=ai_error if ai_error in AI_ERRORS else None,
    )


def _back(page: PageContext, item_id: uuid.UUID, done: str) -> Response:
    return redirect(page.request, f"/inbox/{item_id}?done={done}")


@router.post("/inbox/{item_id}/link/confirm")
def confirm_link(page: Page, _: CsrfDep, item_id: uuid.UUID) -> Response:
    service.confirm_link(page.session, item_id, _actor(page))
    return _back(page, item_id, "linked")


@router.post("/inbox/{item_id}/link/reject")
def reject_link(page: Page, _: CsrfDep, item_id: uuid.UUID) -> Response:
    service.reject_link(page.session, item_id, _actor(page))
    return _back(page, item_id, "unlinked")


@router.post("/inbox/{item_id}/link")
def link(
    page: Page, _: CsrfDep, item_id: uuid.UUID, matter_id: Annotated[uuid.UUID, Form()]
) -> Response:
    service.update_item(page.session, item_id, InboundItemUpdate(matter_id=matter_id), _actor(page))
    return _back(page, item_id, "linked")


@router.post("/inbox/{item_id}/reprocess")
def reprocess(page: Page, _: CsrfDep, item_id: uuid.UUID) -> Response:
    service.reprocess_item(page.session, item_id, _actor(page))
    return _back(page, item_id, "queued")


@router.post("/inbox/{item_id}/archive")
def archive(page: Page, _: CsrfDep, item_id: uuid.UUID) -> Response:
    data = InboundItemUpdate(status=InboundStatus.ARCHIVED)
    service.update_item(page.session, item_id, data, _actor(page))
    return _back(page, item_id, "archived")


@router.post("/inbox/{item_id}/unarchive")
def unarchive(page: Page, _: CsrfDep, item_id: uuid.UUID) -> Response:
    item = _item(page, item_id)
    status = InboundStatus.LINKED if item.matter_id else InboundStatus.NEW
    service.update_item(page.session, item_id, InboundItemUpdate(status=status), _actor(page))
    return _back(page, item_id, "restored")


@router.get("/inbox/{item_id}/files/{index}")
def download(page: Page, item_id: uuid.UUID, index: int) -> Response:
    """An attachment (or the original message), always as a download, never rendered."""
    item = _item(page, item_id)
    if not 0 <= index < len(item.attachments):
        raise NotFoundError("attachment", index)
    meta = item.attachments[index]
    storage: FileStorage = page.request.app.state.storage
    try:
        data = storage.read(meta["storage_key"])
    except (StorageError, KeyError) as exc:
        raise ConflictError("the stored file is missing") from exc
    record(
        page.session,
        _actor(page),
        "inbound.file_download",
        "inbound_item",
        item.id,
        {"index": index, "original": bool(meta.get("original"))},
    )
    page.session.commit()
    filename = str(meta.get("filename") or "file")
    media_type = "application/pdf" if is_pdf(data) else "application/octet-stream"
    ascii_name = filename.encode("ascii", "replace").decode().replace('"', "_")
    return Response(
        data,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
            ),
            # Even if a browser decided to render it: no scripts, no same-origin access.
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


# --- Reply drafts (M5): written by the AI, edited here, never sent by OpenBüro ----------


@router.post("/inbox/{item_id}/drafts")
def create_draft(
    page: Page,
    _: CsrfDep,
    item_id: uuid.UUID,
    instruction: Annotated[str, Form(max_length=2000)] = "",
    language: Annotated[str, Form(max_length=8)] = "auto",
) -> Response:
    packs: dict[str, LoadedPack] = page.request.app.state.packs
    try:
        replies.generate_draft(
            page.session,
            page.request.app.state.ai_provider,
            packs,
            item_id,
            _actor(page),
            instruction=instruction.strip() or None,
            language=language if language in replies.DRAFT_LANGUAGES else "auto",
            redact=page.settings.ai_redact,
        )
    except AIUnavailableError as exc:
        return redirect(page.request, f"/inbox/{item_id}?ai_error={exc.reason}#drafts")
    return redirect(page.request, f"/inbox/{item_id}?done=draft_created#drafts")


@router.post("/inbox/drafts/{draft_id}")
def save_draft(
    page: Page,
    _: CsrfDep,
    draft_id: uuid.UUID,
    subject: Annotated[str, Form(max_length=1000)],
    body: Annotated[str, Form(max_length=100_000)],
) -> Response:
    draft = replies.update_draft(page.session, draft_id, subject, body, _actor(page))
    return redirect(page.request, f"/inbox/{draft.inbound_item_id}?done=draft_saved#drafts")


@router.post("/inbox/drafts/{draft_id}/delete")
def delete_draft(page: Page, _: CsrfDep, draft_id: uuid.UUID) -> Response:
    item_id = replies.delete_draft(page.session, draft_id, _actor(page))
    return redirect(page.request, f"/inbox/{item_id}?done=draft_deleted#drafts")


@router.get("/inbox/drafts/{draft_id}/eml")
def download_draft(page: Page, draft_id: uuid.UUID) -> Response:
    """An unsent e-mail file: Outlook and most mail programs open it as a new message."""
    draft = replies.get_draft(page.session, draft_id)
    data = replies.to_eml(page.session, draft, _actor(page))
    return Response(
        data,
        media_type="message/rfc822",
        headers={
            "Content-Disposition": 'attachment; filename="reply.eml"',
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )
