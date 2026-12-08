"""Approvals and the deadline calendar.

- /approvals: everything waiting for a human decision (proposed deadlines and tasks).
- /approvals/deadline/{id}: one deadline with its computation; a lawyer recomputes it
  from the real service date, then approves or rejects it. A guessed service date must
  be confirmed (recomputed) first: the service refuses to approve it otherwise.
- /calendar: a month with deadlines, public holidays and the court recess.
"""

import calendar as cal
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.api.deps import CsrfDep
from core.audit.service import Actor
from core.deadlines import service as deadlines
from core.deadlines.models import Deadline
from core.deadlines.schemas import DeadlineRecompute
from core.inbound.models import InboundItem
from core.matters.models import Matter
from core.packs.interface import HolidayKind
from core.packs.loader import LoadedPack
from core.proposals import ProposalAction, ProposalStatus
from core.tasks import service as tasks
from core.tasks.models import Task
from core.users.models import UserRole
from core.web.context import Page, PageContext, redirect

router = APIRouter(include_in_schema=False)

UPCOMING_DAYS = 14
ACTIVE = (ProposalStatus.PROPOSED, ProposalStatus.APPROVED)


def _actor(page: PageContext) -> Actor:
    assert page.user is not None
    return Actor.user(page.user.id, role=page.user.role.value)


def _today(page: PageContext) -> date:
    return datetime.now(ZoneInfo(page.settings.timezone)).date()


def _is_lawyer(page: PageContext) -> bool:
    return page.user is not None and page.user.role is UserRole.LAWYER


def _safe_back(back: str, default: str) -> str:
    return back if back.startswith("/") and not back.startswith("//") else default


def _matter_titles(session: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    stmt = select(Matter.id, Matter.title).where(Matter.id.in_(wanted))
    return {row.id: row.title for row in session.execute(stmt)}


def _item_subjects(session: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    stmt = select(InboundItem.id, InboundItem.subject).where(InboundItem.id.in_(wanted))
    return {row.id: row.subject or "" for row in session.execute(stmt)}


# --- Approvals ---------------------------------------------------------------------------


@router.get("/approvals")
def approvals(page: Page, done: str | None = None) -> Response:
    session = page.session
    proposed_deadlines = list(
        session.scalars(
            select(Deadline)
            .where(Deadline.status == ProposalStatus.PROPOSED)
            .order_by(Deadline.due_date, Deadline.created_at)
        )
    )
    proposed_tasks = list(
        session.scalars(
            select(Task)
            .where(Task.status == ProposalStatus.PROPOSED)
            .order_by(Task.due_at.is_(None), Task.due_at, Task.created_at)
        )
    )
    records: list[Deadline | Task] = [*proposed_deadlines, *proposed_tasks]
    return page.render(
        "approvals/list.html",
        deadlines=proposed_deadlines,
        tasks=proposed_tasks,
        matters=_matter_titles(session, {r.matter_id for r in records}),
        items=_item_subjects(session, {r.inbound_item_id for r in records}),
        is_lawyer=_is_lawyer(page),
        today=_today(page),
        estimate=deadlines.trigger_is_estimate,
        done=done,
    )


@router.get("/approvals/deadline/{deadline_id}")
def deadline_detail(page: Page, deadline_id: uuid.UUID, done: str | None = None) -> Response:
    deadline = deadlines.get_deadline(page.session, deadline_id)
    session = page.session
    computed = bool(deadline.pack_id and deadline.rule_id)
    return page.render(
        "approvals/deadline.html",
        d=deadline,
        matter=session.get(Matter, deadline.matter_id) if deadline.matter_id else None,
        item=session.get(InboundItem, deadline.inbound_item_id)
        if deadline.inbound_item_id
        else None,
        computed=computed,
        context=deadlines.computed_context(session, deadline) if computed else None,
        estimated=deadlines.trigger_is_estimate(deadline),
        is_lawyer=_is_lawyer(page),
        today=_today(page),
        done=done,
    )


def _to_deadline(page: PageContext, deadline_id: uuid.UUID, done: str) -> Response:
    return redirect(page.request, f"/approvals/deadline/{deadline_id}?done={done}")


@router.post("/approvals/deadline/{deadline_id}/recompute")
def recompute(
    page: Page,
    _: CsrfDep,
    deadline_id: uuid.UUID,
    trigger_date: Annotated[date, Form()],
    court_recess_exempt: Annotated[bool, Form()] = False,
) -> Response:
    packs: dict[str, LoadedPack] = page.request.app.state.packs
    data = DeadlineRecompute(trigger_date=trigger_date, court_recess_exempt=court_recess_exempt)
    deadlines.recompute_deadline(page.session, packs, deadline_id, data, _actor(page))
    return _to_deadline(page, deadline_id, "recomputed")


@router.post("/approvals/deadline/{deadline_id}/{action}")
def act_on_deadline(
    page: Page, _: CsrfDep, deadline_id: uuid.UUID, action: ProposalAction
) -> Response:
    deadlines.act_on_deadline(page.session, deadline_id, action, _actor(page))
    return _to_deadline(page, deadline_id, f"deadline_{action.value}")


@router.post("/approvals/task/{task_id}/{action}")
def act_on_task(
    page: Page,
    _: CsrfDep,
    task_id: uuid.UUID,
    action: ProposalAction,
    back: Annotated[str, Form(max_length=500)] = "/approvals",
) -> Response:
    tasks.act_on_task(page.session, task_id, action, _actor(page))
    target = _safe_back(back, "/approvals")
    separator = "&" if "?" in target else "?"
    return redirect(page.request, f"{target}{separator}done=task_{action.value}")


# --- Calendar ----------------------------------------------------------------------------


@dataclass
class Day:
    date: date
    in_month: bool
    holidays: list[tuple[str, str]] = field(default_factory=list)  # (name, kind)
    recess: list[str] = field(default_factory=list)
    deadlines: list[Deadline] = field(default_factory=list)


def _holidays(packs: dict[str, LoadedPack], start: date, end: date) -> dict[date, Day]:
    days: dict[date, Day] = {}
    label = len(packs) > 1  # with several jurisdictions, say whose holiday it is
    for pack_id, loaded in packs.items():
        for year in range(start.year, end.year + 1):
            for h in loaded.pack.holidays(year):
                if h.region is not None:
                    continue  # regional holidays need the matter's region: not on this view
                name = f"{pack_id.upper()}: {h.name}" if label else h.name
                current = max(h.start, start)
                while current <= min(h.end, end):
                    day = days.setdefault(current, Day(current, True))
                    if h.kind is HolidayKind.COURT_RECESS:
                        day.recess.append(name)
                    else:
                        day.holidays.append((name, h.kind.value))
                    current += timedelta(days=1)
    return days


def _month(value: str | None, today: date) -> date:
    if value:
        try:
            year, month = (int(p) for p in value.split("-"))
            return date(year, month, 1)
        except ValueError:
            pass
    return today.replace(day=1)


@router.get("/calendar")
def calendar_page(
    page: Page,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> Response:
    session = page.session
    today = _today(page)
    first = _month(month, today)
    weeks_raw = cal.Calendar(firstweekday=0).monthdatescalendar(first.year, first.month)
    start, end = weeks_raw[0][0], weeks_raw[-1][-1]

    by_day = _holidays(page.request.app.state.packs, start, end)
    month_deadlines = list(
        session.scalars(
            select(Deadline)
            .where(
                Deadline.due_date.between(start, end),
                Deadline.status.in_((*ACTIVE, ProposalStatus.DONE)),
            )
            .order_by(Deadline.due_date, Deadline.title)
        )
    )
    for d in month_deadlines:
        by_day.setdefault(d.due_date, Day(d.due_date, True)).deadlines.append(d)
    weeks = [
        [
            Day(
                day,
                day.month == first.month,
                by_day[day].holidays if day in by_day else [],
                by_day[day].recess if day in by_day else [],
                by_day[day].deadlines if day in by_day else [],
            )
            for day in week
        ]
        for week in weeks_raw
    ]
    agenda = [d for week in weeks for d in week if d.in_month and (d.deadlines or d.holidays)]

    # Open approved deadlines that are overdue or due soon, whatever month is shown.
    upcoming = list(
        session.scalars(
            select(Deadline)
            .where(
                Deadline.status.in_(ACTIVE),
                Deadline.due_date <= today + timedelta(days=UPCOMING_DAYS),
            )
            .order_by(Deadline.due_date)
            .limit(100)
        )
    )
    prev_month = (first - timedelta(days=1)).replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    return page.render(
        "calendar.html",
        first=first,
        weeks=weeks,
        agenda=agenda,
        upcoming=upcoming,
        upcoming_days=UPCOMING_DAYS,
        recess_names=sorted({n for w in weeks for d in w if d.in_month for n in d.recess}),
        matters=_matter_titles(session, {d.matter_id for d in [*month_deadlines, *upcoming]}),
        today=today,
        prev_month=f"{prev_month:%Y-%m}",
        next_month=f"{next_month:%Y-%m}",
        this_month=f"{today:%Y-%m}",
        weekdays=range(7),
    )
