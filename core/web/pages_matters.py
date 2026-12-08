"""Matters and clients: lists with search, detail pages, create and edit forms.

Audit entries list which fields changed, never their values (see core/matters/service).
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Form, Query
from fastapi.responses import Response
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from core.api.deps import CsrfDep
from core.assistant import questions
from core.assistant import service as assistant
from core.assistant.knowledge import knowledge_configs
from core.audit.service import Actor
from core.deadlines.models import Deadline
from core.errors import AIUnavailableError
from core.inbound.models import InboundItem
from core.matters import service
from core.matters.models import Client, ClientKind, Matter, MatterStatus
from core.matters.schemas import ClientCreate, ClientUpdate, MatterCreate, MatterUpdate
from core.packs.loader import LoadedPack
from core.tasks.models import Task
from core.web.context import Page, PageContext, redirect
from core.web.forms import format_pairs, parse_pairs, text_or_none

router = APIRouter(include_in_schema=False)

PAGE_SIZE = 50
MATTER_TABS = {"open": MatterStatus.OPEN, "closed": MatterStatus.CLOSED, "all": None}
Text = Annotated[str, Form(max_length=5000)]
Short = Annotated[str, Form(max_length=300)]
FormError = tuple[str, dict[str, str]]  # translation key and its values


def _actor(page: PageContext) -> Actor:
    assert page.user is not None
    return Actor.user(page.user.id, role=page.user.role.value)


def _packs(page: PageContext) -> dict[str, LoadedPack]:
    packs: dict[str, LoadedPack] = page.request.app.state.packs
    return packs


def _clients(session: Session) -> list[tuple[uuid.UUID, str]]:
    rows = session.execute(select(Client.id, Client.name).order_by(Client.name).limit(2000))
    return [(r.id, r.name) for r in rows]


# --- Matters -----------------------------------------------------------------------------


@router.get("/office/matters")
def matters(
    page: Page,
    tab: Annotated[str, Query(max_length=10)] = "open",
    q: Annotated[str, Query(max_length=200)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    tab = tab if tab in MATTER_TABS else "open"
    stmt = (
        select(Matter, Client.name)
        .join(Client, Client.id == Matter.client_id)
        .order_by(Matter.updated_at.desc(), Matter.id)
    )
    status = MATTER_TABS[tab]
    if status is not None:
        stmt = stmt.where(Matter.status == status)
    query = q.strip()
    if query:
        stmt = stmt.where(
            or_(
                Matter.title.icontains(query, autoescape=True),
                Matter.reference.icontains(query, autoescape=True),
                Client.name.icontains(query, autoescape=True),
                cast(Matter.file_numbers, String).icontains(query, autoescape=True),
            )
        )
    rows = page.session.execute(stmt.offset(offset).limit(PAGE_SIZE + 1)).all()
    context: dict[str, Any] = {
        "rows": rows[:PAGE_SIZE],
        "has_more": len(rows) > PAGE_SIZE,
        "offset": offset,
        "page_size": PAGE_SIZE,
        "tab": tab,
        "tabs": list(MATTER_TABS),
        "q": query,
    }
    template = (
        "matters/_list.html" if page.request.headers.get("HX-Request") else "matters/list.html"
    )
    return page.render(template, **context)


def _matter_form(
    page: PageContext,
    *,
    matter: Matter | None = None,
    values: dict[str, Any] | None = None,
    error: FormError | None = None,
    status_code: int = 200,
) -> Response:
    if values is None:
        values = {
            "title": matter.title if matter else "",
            "client_id": str(matter.client_id)
            if matter
            else page.request.query_params.get("client_id", ""),
            "reference": (matter.reference if matter else None) or "",
            "pack_id": (matter.pack_id if matter else None)
            or (next(iter(_packs(page)), "") if len(_packs(page)) == 1 else ""),
            "file_numbers": format_pairs(matter.file_numbers) if matter else "",
            "court": (matter.court if matter else None) or "",
            "region": (matter.region if matter else None) or "",
            "court_recess_exempt": bool(matter and matter.court_recess_exempt),
            "status": matter.status.value if matter else "open",
            "notes": (matter.notes if matter else None) or "",
        }
    return page.render(
        "matters/form.html",
        status_code=status_code,
        matter=matter,
        v=values,
        error=error,
        clients=_clients(page.session),
        packs=_packs(page),
        statuses=[s.value for s in MatterStatus],
    )


@router.get("/office/matters/new")
def new_matter(page: Page) -> Response:
    return _matter_form(page)


def _matter_values(
    page: PageContext,
    title: str,
    client_id: str,
    reference: str,
    pack_id: str,
    file_numbers: str,
    court: str,
    region: str,
    court_recess_exempt: bool,
    notes: str,
    status: str,
) -> tuple[dict[str, Any], dict[str, Any] | None, FormError | None]:
    """(form values to show again, clean data or None, error key)."""
    shown = {
        "title": title,
        "client_id": client_id,
        "reference": reference,
        "pack_id": pack_id,
        "file_numbers": file_numbers,
        "court": court,
        "region": region,
        "court_recess_exempt": court_recess_exempt,
        "status": status,
        "notes": notes,
    }
    try:
        numbers = parse_pairs(file_numbers)
    except ValueError as exc:
        return shown, None, ("matter.error.file_numbers", {"line": str(exc)})
    if pack_id and pack_id not in _packs(page):
        return shown, None, ("matter.error.pack", {})
    if not title.strip():
        return shown, None, ("matter.error.title", {})
    try:
        client = uuid.UUID(client_id)
    except ValueError:
        return shown, None, ("matter.error.client", {})
    data = {
        "title": title.strip(),
        "client_id": client,
        "reference": text_or_none(reference),
        "pack_id": pack_id or None,
        "file_numbers": numbers,
        "court": text_or_none(court),
        "region": text_or_none(region),
        "court_recess_exempt": court_recess_exempt,
        "notes": text_or_none(notes),
    }
    return shown, data, None


@router.post("/office/matters/new")
def create_matter(
    page: Page,
    _: CsrfDep,
    title: Short = "",
    client_id: Short = "",
    reference: Short = "",
    pack_id: Short = "",
    file_numbers: Text = "",
    court: Short = "",
    region: Short = "",
    court_recess_exempt: Annotated[bool, Form()] = False,
    notes: Text = "",
) -> Response:
    shown, data, error = _matter_values(
        page,
        title,
        client_id,
        reference,
        pack_id,
        file_numbers,
        court,
        region,
        court_recess_exempt,
        notes,
        "open",
    )
    if data is None:
        return _matter_form(page, values=shown, error=error, status_code=422)
    matter = service.create_matter(page.session, MatterCreate(**data), _actor(page))
    return redirect(page.request, f"/office/matters/{matter.id}?done=matter_created")


AI_ERRORS = frozenset({"off", "refused", "failed", "knowledge"})


@router.get("/office/matters/{matter_id}")
def matter_detail(
    page: Page,
    matter_id: uuid.UUID,
    done: str | None = None,
    ai_error: Annotated[str | None, Query(max_length=20)] = None,
) -> Response:
    session = page.session
    matter = service.get_matter(session, matter_id)
    summary = assistant.latest_summary(session, matter.id)
    return page.render(
        "matters/detail.html",
        matter=matter,
        client=session.get(Client, matter.client_id),
        items=list(
            session.scalars(
                select(InboundItem)
                .where(InboundItem.matter_id == matter.id)
                .order_by(InboundItem.received_at.desc())
                .limit(PAGE_SIZE)
            )
        ),
        deadlines=list(
            session.scalars(
                select(Deadline).where(Deadline.matter_id == matter.id).order_by(Deadline.due_date)
            )
        ),
        tasks=list(
            session.scalars(
                select(Task).where(Task.matter_id == matter.id).order_by(Task.created_at.desc())
            )
        ),
        done=done,
        summary=summary,
        summary_stale=bool(summary and assistant.is_stale(session, summary)),
        ai_on=page.request.app.state.ai_provider is not None,
        ai_error=ai_error if ai_error in AI_ERRORS else None,
        questions=questions.recent_questions(session, matter.id),
        knowledge=[c.title or c.name for c in knowledge_configs(_packs(page))],
    )


@router.post("/office/matters/{matter_id}/questions")
def ask_question(
    page: Page,
    _: CsrfDep,
    matter_id: uuid.UUID,
    question: Annotated[str, Form(max_length=2000)] = "",
) -> Response:
    if not question.strip():
        return redirect(page.request, f"/office/matters/{matter_id}#questions")
    try:
        questions.ask(
            page.session,
            page.request.app.state.ai_provider,
            _packs(page),
            matter_id,
            question,
            _actor(page),
            language=page.lang,
            redact=page.settings.ai_redact,
        )
    except AIUnavailableError as exc:
        return redirect(
            page.request, f"/office/matters/{matter_id}?ai_error={exc.reason}#questions"
        )
    return redirect(page.request, f"/office/matters/{matter_id}?done=answered#questions")


@router.post("/office/matters/{matter_id}/summary")
def create_summary(page: Page, _: CsrfDep, matter_id: uuid.UUID) -> Response:
    assert page.user is not None
    try:
        assistant.generate_summary(
            page.session,
            page.request.app.state.ai_provider,
            _packs(page),
            matter_id,
            _actor(page),
            language=page.lang,
            redact=page.settings.ai_redact,
        )
    except AIUnavailableError as exc:
        return redirect(page.request, f"/office/matters/{matter_id}?ai_error={exc.reason}#summary")
    return redirect(page.request, f"/office/matters/{matter_id}?done=summary_created#summary")


@router.get("/office/matters/{matter_id}/edit")
def edit_matter(page: Page, matter_id: uuid.UUID) -> Response:
    return _matter_form(page, matter=service.get_matter(page.session, matter_id))


@router.post("/office/matters/{matter_id}/edit")
def update_matter(
    page: Page,
    _: CsrfDep,
    matter_id: uuid.UUID,
    title: Short = "",
    client_id: Short = "",
    reference: Short = "",
    pack_id: Short = "",
    file_numbers: Text = "",
    court: Short = "",
    region: Short = "",
    court_recess_exempt: Annotated[bool, Form()] = False,
    notes: Text = "",
    status: Short = "open",
) -> Response:
    matter = service.get_matter(page.session, matter_id)
    shown, data, error = _matter_values(
        page,
        title,
        client_id,
        reference,
        pack_id,
        file_numbers,
        court,
        region,
        court_recess_exempt,
        notes,
        status,
    )
    if data is not None and status not in {s.value for s in MatterStatus}:
        data, error = None, ("matter.error.status", {})
    if data is None:
        return _matter_form(page, matter=matter, values=shown, error=error, status_code=422)
    data.pop("client_id")  # a matter does not change its client
    update = MatterUpdate(**data, status=MatterStatus(status))
    service.update_matter(page.session, matter_id, update, _actor(page))
    return redirect(page.request, f"/office/matters/{matter_id}?done=saved")


# --- Clients -----------------------------------------------------------------------------


@router.get("/office/clients")
def clients(
    page: Page,
    q: Annotated[str, Query(max_length=200)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    query = q.strip()
    rows = service.list_clients(page.session, q=query or None, limit=PAGE_SIZE + 1, offset=offset)
    ids = [c.id for c in rows[:PAGE_SIZE]]
    counts = (
        dict(
            page.session.execute(
                select(Matter.client_id, func.count())
                .where(Matter.client_id.in_(ids), Matter.status == MatterStatus.OPEN)
                .group_by(Matter.client_id)
            ).all()
        )
        if ids
        else {}
    )
    context: dict[str, Any] = {
        "clients": rows[:PAGE_SIZE],
        "open_matters": counts,
        "has_more": len(rows) > PAGE_SIZE,
        "offset": offset,
        "page_size": PAGE_SIZE,
        "q": query,
    }
    template = (
        "matters/_clients.html"
        if page.request.headers.get("HX-Request")
        else "matters/clients.html"
    )
    return page.render(template, **context)


def _client_form(
    page: PageContext,
    *,
    client: Client | None = None,
    values: dict[str, Any] | None = None,
    error: FormError | None = None,
    similar: list[Client] | None = None,
    status_code: int = 200,
) -> Response:
    if values is None:
        values = {
            "kind": client.kind.value if client else "person",
            "name": client.name if client else "",
            "email": (client.email if client else None) or "",
            "phone": (client.phone if client else None) or "",
            "address": (client.address if client else None) or "",
            "notes": (client.notes if client else None) or "",
        }
    return page.render(
        "matters/client_form.html",
        status_code=status_code,
        client=client,
        v=values,
        error=error,
        similar=similar or [],
        kinds=[k.value for k in ClientKind],
    )


@router.get("/office/clients/new")
def new_client(page: Page) -> Response:
    return _client_form(page)


def _client_data(
    kind: str, name: str, email: str, phone: str, address: str, notes: str
) -> tuple[dict[str, Any], FormError | None]:
    shown = {
        "kind": kind,
        "name": name,
        "email": email,
        "phone": phone,
        "address": address,
        "notes": notes,
    }
    if kind not in {k.value for k in ClientKind}:
        return shown, ("client.error.kind", {})
    if not name.strip():
        return shown, ("client.error.name", {})
    return shown, None


@router.post("/office/clients/new")
def create_client(
    page: Page,
    _: CsrfDep,
    kind: Short = "person",
    name: Short = "",
    email: Short = "",
    phone: Short = "",
    address: Text = "",
    notes: Text = "",
    confirmed: Annotated[bool, Form()] = False,
) -> Response:
    shown, error = _client_data(kind, name, email, phone, address, notes)
    if error:
        return _client_form(page, values=shown, error=error, status_code=422)
    # Same or similar name already on file? Show them before creating a second record.
    similar = service.list_clients(page.session, q=name.strip(), limit=10)
    if similar and not confirmed:
        return _client_form(page, values=shown, similar=similar, status_code=200)
    data = ClientCreate(
        kind=ClientKind(kind),
        name=name.strip(),
        email=text_or_none(email),
        phone=text_or_none(phone),
        address=text_or_none(address),
        notes=text_or_none(notes),
    )
    client = service.create_client(page.session, data, _actor(page))
    return redirect(page.request, f"/office/clients/{client.id}?done=client_created")


@router.get("/office/clients/{client_id}")
def client_detail(page: Page, client_id: uuid.UUID, done: str | None = None) -> Response:
    client = service.get_client(page.session, client_id)
    return page.render(
        "matters/client.html",
        client=client,
        matters=service.list_matters(page.session, client_id=client.id, limit=500),
        done=done,
    )


@router.get("/office/clients/{client_id}/edit")
def edit_client(page: Page, client_id: uuid.UUID) -> Response:
    return _client_form(page, client=service.get_client(page.session, client_id))


@router.post("/office/clients/{client_id}/edit")
def update_client(
    page: Page,
    _: CsrfDep,
    client_id: uuid.UUID,
    kind: Short = "person",
    name: Short = "",
    email: Short = "",
    phone: Short = "",
    address: Text = "",
    notes: Text = "",
) -> Response:
    client = service.get_client(page.session, client_id)
    shown, error = _client_data(kind, name, email, phone, address, notes)
    if error:
        return _client_form(page, client=client, values=shown, error=error, status_code=422)
    data = ClientUpdate(
        kind=ClientKind(kind),
        name=name.strip(),
        email=text_or_none(email),
        phone=text_or_none(phone),
        address=text_or_none(address),
        notes=text_or_none(notes),
    )
    service.update_client(page.session, client_id, data, _actor(page))
    return redirect(page.request, f"/office/clients/{client_id}?done=saved")
