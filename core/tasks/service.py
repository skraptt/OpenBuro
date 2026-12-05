import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.service import Actor, record
from core.errors import ConflictError, NotFoundError
from core.inbound.service import get_item
from core.matters.service import get_matter
from core.proposals import ProposalAction, ProposalStatus, decide, initial_state
from core.schemas import changed_fields
from core.tasks.models import Task
from core.tasks.schemas import TaskCreate, TaskUpdate
from core.users.service import get_user

FINAL_STATES = (ProposalStatus.REJECTED, ProposalStatus.DONE)


def get_task(session: Session, task_id: uuid.UUID) -> Task:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFoundError("task", task_id)
    return task


def list_tasks(
    session: Session,
    *,
    status: ProposalStatus | None = None,
    matter_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Task]:
    stmt = select(Task).order_by(Task.due_at.asc().nulls_last(), Task.created_at, Task.id)
    if status is not None:
        stmt = stmt.where(Task.status == status)
    if matter_id is not None:
        stmt = stmt.where(Task.matter_id == matter_id)
    if assignee_id is not None:
        stmt = stmt.where(Task.assignee_id == assignee_id)
    return list(session.scalars(stmt.limit(limit).offset(offset)))


def _check_refs(
    session: Session,
    *,
    matter_id: uuid.UUID | None = None,
    inbound_item_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
) -> None:
    if matter_id is not None:
        get_matter(session, matter_id)
    if inbound_item_id is not None:
        get_item(session, inbound_item_id)
    if assignee_id is not None:
        get_user(session, assignee_id)


def create_task(session: Session, data: TaskCreate, actor: Actor) -> Task:
    _check_refs(
        session,
        matter_id=data.matter_id,
        inbound_item_id=data.inbound_item_id,
        assignee_id=data.assignee_id,
    )
    task = Task(**data.model_dump(exclude={"propose"}))
    initial_state(task, actor, propose=data.propose)
    session.add(task)
    session.flush()
    record(session, actor, "task.create", "task", task.id, {"status": task.status.value})
    session.commit()
    return task


def update_task(session: Session, task_id: uuid.UUID, data: TaskUpdate, actor: Actor) -> Task:
    task = get_task(session, task_id)
    if task.status in FINAL_STATES:
        raise ConflictError(f"a {task.status.value} task can no longer be edited")
    changes = changed_fields(data)
    _check_refs(session, matter_id=changes.get("matter_id"), assignee_id=changes.get("assignee_id"))
    for field, value in changes.items():
        setattr(task, field, value)
    record(session, actor, "task.update", "task", task.id, {"fields": sorted(changes)})
    session.commit()
    return task


def act_on_task(session: Session, task_id: uuid.UUID, action: ProposalAction, actor: Actor) -> Task:
    task = get_task(session, task_id)
    decide(session, task, "task", task.id, action, actor)
    return task
