import uuid

from fastapi import APIRouter, status

from core.api.deps import ActorDep, PageDep, SessionDep
from core.proposals import ProposalAction, ProposalStatus
from core.tasks import service
from core.tasks.models import Task
from core.tasks.schemas import TaskCreate, TaskRead, TaskUpdate

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskRead])
def list_tasks(
    session: SessionDep,
    page: PageDep,
    status: ProposalStatus | None = None,
    matter_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
) -> list[Task]:
    return service.list_tasks(
        session,
        status=status,
        matter_id=matter_id,
        assignee_id=assignee_id,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_task(data: TaskCreate, session: SessionDep, actor: ActorDep) -> Task:
    return service.create_task(session, data, actor)


@router.get("/{task_id}", response_model=TaskRead)
def get_task(task_id: uuid.UUID, session: SessionDep) -> Task:
    return service.get_task(session, task_id)


@router.patch("/{task_id}", response_model=TaskRead)
def update_task(task_id: uuid.UUID, data: TaskUpdate, session: SessionDep, actor: ActorDep) -> Task:
    return service.update_task(session, task_id, data, actor)


@router.post("/{task_id}/{action}", response_model=TaskRead)
def act_on_task(
    task_id: uuid.UUID, action: ProposalAction, session: SessionDep, actor: ActorDep
) -> Task:
    """approve / reject a proposed task, or complete an approved one."""
    return service.act_on_task(session, task_id, action, actor)
