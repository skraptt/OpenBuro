import uuid
from datetime import date

from fastapi import APIRouter, status

from core.api.deps import ActorDep, LawyerDep, PacksDep, PageDep, SessionDep
from core.deadlines import service
from core.deadlines.models import Deadline
from core.deadlines.schemas import (
    DeadlineCompute,
    DeadlineCreate,
    DeadlineFromRule,
    DeadlineRead,
    DeadlineRecompute,
    DeadlineUpdate,
)
from core.packs.interface import DeadlineComputation
from core.proposals import ProposalAction, ProposalStatus

router = APIRouter(prefix="/deadlines", tags=["deadlines"])


@router.get("", response_model=list[DeadlineRead])
def list_deadlines(
    session: SessionDep,
    page: PageDep,
    status: ProposalStatus | None = None,
    matter_id: uuid.UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
) -> list[Deadline]:
    return service.list_deadlines(
        session,
        status=status,
        matter_id=matter_id,
        due_from=due_from,
        due_to=due_to,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=DeadlineRead, status_code=status.HTTP_201_CREATED)
def create_deadline(data: DeadlineCreate, session: SessionDep, actor: ActorDep) -> Deadline:
    return service.create_deadline(session, data, actor)


@router.post("/compute", response_model=DeadlineComputation)
def compute(data: DeadlineCompute, session: SessionDep, packs: PacksDep) -> DeadlineComputation:
    """Compute a deadline from a pack rule, with its explanation. Nothing is stored."""
    return service.compute(session, packs, data)


@router.post("/from-rule", response_model=DeadlineRead, status_code=status.HTTP_201_CREATED)
def create_from_rule(
    data: DeadlineFromRule, session: SessionDep, packs: PacksDep, actor: ActorDep
) -> Deadline:
    """Compute and store a deadline. Check the warnings in ``computation`` before relying on it."""
    return service.create_from_rule(session, packs, data, actor)


@router.get("/{deadline_id}", response_model=DeadlineRead)
def get_deadline(deadline_id: uuid.UUID, session: SessionDep) -> Deadline:
    return service.get_deadline(session, deadline_id)


@router.patch("/{deadline_id}", response_model=DeadlineRead)
def update_deadline(
    deadline_id: uuid.UUID,
    data: DeadlineUpdate,
    session: SessionDep,
    actor: ActorDep,
    _: LawyerDep,
) -> Deadline:
    """Lawyers only."""
    return service.update_deadline(session, deadline_id, data, actor)


@router.post("/{deadline_id}/recompute", response_model=DeadlineRead)
def recompute_deadline(
    deadline_id: uuid.UUID,
    data: DeadlineRecompute,
    session: SessionDep,
    packs: PacksDep,
    actor: ActorDep,
    _: LawyerDep,
) -> Deadline:
    """Compute again from the real trigger date; confirms an estimated one. Lawyers only."""
    return service.recompute_deadline(session, packs, deadline_id, data, actor)


@router.post("/{deadline_id}/{action}", response_model=DeadlineRead)
def act_on_deadline(
    deadline_id: uuid.UUID,
    action: ProposalAction,
    session: SessionDep,
    actor: ActorDep,
    _: LawyerDep,
) -> Deadline:
    """approve / reject a proposed deadline, or complete an approved one. Lawyers only.

    A deadline whose trigger date is an estimate cannot be approved until it has been
    recomputed (confirmed) with the real date.
    """
    return service.act_on_deadline(session, deadline_id, action, actor)
