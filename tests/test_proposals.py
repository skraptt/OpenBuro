"""Pure lifecycle rules, no database."""

import uuid

import pytest

from core.audit.models import ActorKind
from core.audit.service import Actor
from core.errors import ConflictError
from core.proposals import ProposalAction, ProposalStatus, apply_transition, initial_state
from core.tasks.models import Task

USER = uuid.uuid4()


def _task(status: ProposalStatus) -> Task:
    return Task(title="t", status=status, origin=ActorKind.AI)


@pytest.mark.parametrize(
    ("start", "action", "end"),
    [
        (ProposalStatus.PROPOSED, ProposalAction.APPROVE, ProposalStatus.APPROVED),
        (ProposalStatus.PROPOSED, ProposalAction.REJECT, ProposalStatus.REJECTED),
        (ProposalStatus.APPROVED, ProposalAction.COMPLETE, ProposalStatus.DONE),
    ],
)
def test_allowed_transitions(
    start: ProposalStatus, action: ProposalAction, end: ProposalStatus
) -> None:
    task = _task(start)
    assert apply_transition(task, action, USER) == (start, end)
    assert task.status is end


@pytest.mark.parametrize(
    ("start", "action"),
    [
        (ProposalStatus.APPROVED, ProposalAction.APPROVE),
        (ProposalStatus.REJECTED, ProposalAction.APPROVE),
        (ProposalStatus.DONE, ProposalAction.REJECT),
        (ProposalStatus.PROPOSED, ProposalAction.COMPLETE),
        (ProposalStatus.REJECTED, ProposalAction.COMPLETE),
    ],
)
def test_forbidden_transitions(start: ProposalStatus, action: ProposalAction) -> None:
    with pytest.raises(ConflictError):
        apply_transition(_task(start), action, USER)


def test_decision_records_who_and_when() -> None:
    task = _task(ProposalStatus.PROPOSED)
    apply_transition(task, ProposalAction.REJECT, USER)
    assert task.decided_by_id == USER
    assert task.decided_at is not None


def test_user_created_record_is_approved_immediately() -> None:
    task = Task(title="t")
    initial_state(task, Actor.user(USER), propose=False)
    assert task.status is ProposalStatus.APPROVED
    assert task.origin is ActorKind.USER
    assert task.decided_by_id == USER


def test_user_can_create_an_explicit_proposal() -> None:
    task = Task(title="t")
    initial_state(task, Actor.user(USER), propose=True)
    assert task.status is ProposalStatus.PROPOSED
    assert task.decided_by_id is None


def test_ai_created_record_is_always_a_proposal() -> None:
    task = Task(title="t")
    initial_state(task, Actor.ai("some-model"), propose=False)
    assert task.status is ProposalStatus.PROPOSED
    assert task.origin is ActorKind.AI
