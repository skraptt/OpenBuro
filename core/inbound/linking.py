"""Find the matter an inbound item belongs to (link step of the pipeline).

Certain matches are linked automatically (and can be undone by the lawyer):
- thread: the item replies to a message that is already linked to a matter
- file_number: an official file number found by the pack's patterns matches exactly
  one open matter
- client_email: the sender is a client with exactly one open matter

Everything else is at most a suggestion that a lawyer confirms or rejects:
- file numbers that only the AI found (a model can misread or invent them)
- a client with several open matters (the most recently updated one is suggested)
"""

import re
import uuid
from dataclasses import dataclass
from email.utils import parseaddr

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.inbound.models import InboundItem, LinkMethod
from core.matters.models import Client, Matter, MatterStatus

_FILE_NUMBER = re.compile(r"(\d{4})\s*/\s*(\d{1,7})")


@dataclass(frozen=True)
class LinkCandidate:
    matter_id: uuid.UUID
    method: LinkMethod
    auto: bool


def normalize_file_number(value: str) -> str:
    """'2026 / 0123' -> '2026/123'; other formats: case- and space-insensitive."""
    match = _FILE_NUMBER.fullmatch(value.strip())
    if match:
        return f"{int(match.group(1))}/{int(match.group(2))}"
    return re.sub(r"\s+", "", value).casefold()


def sender_address(sender: str | None) -> str | None:
    address = parseaddr(sender or "")[1].strip().lower()
    return address if "@" in address else None


def _thread_match(session: Session, item: InboundItem) -> uuid.UUID | None:
    ids = [i for i in [item.in_reply_to, *item.references] if i]
    if not ids:
        return None
    stmt = (
        select(InboundItem.matter_id)
        .where(
            InboundItem.message_id.in_(ids),
            InboundItem.matter_id.is_not(None),
            InboundItem.id != item.id,
        )
        .order_by(InboundItem.received_at.desc())
        .limit(1)
    )
    return session.scalar(stmt)


def _matters_by_file_number(session: Session, numbers: set[str]) -> list[uuid.UUID]:
    if not numbers:
        return []
    wanted = {normalize_file_number(n) for n in numbers}
    stmt = select(Matter.id, Matter.file_numbers).where(
        Matter.status == MatterStatus.OPEN, Matter.file_numbers != {}
    )
    return [
        matter_id
        for matter_id, file_numbers in session.execute(stmt)
        if wanted & {normalize_file_number(str(v)) for v in file_numbers.values()}
    ]


def _matters_of_sender(session: Session, address: str | None) -> list[uuid.UUID]:
    if not address:
        return []
    stmt = (
        select(Matter.id)
        .join(Client, Client.id == Matter.client_id)
        .where(func.lower(Client.email) == address, Matter.status == MatterStatus.OPEN)
        .order_by(Matter.updated_at.desc(), Matter.id)
    )
    return list(session.scalars(stmt))


def find_link(
    session: Session,
    item: InboundItem,
    *,
    exact_numbers: set[str],
    ai_numbers: set[str],
    excluded: frozenset[uuid.UUID] = frozenset(),
) -> LinkCandidate | None:
    """Best matter for ``item``; ``excluded`` are matters a lawyer already rejected."""
    thread = _thread_match(session, item)
    if thread is not None and thread not in excluded:
        return LinkCandidate(thread, LinkMethod.THREAD, auto=True)

    # "Exactly one" is judged before rejected matters are removed: when a lawyer rejects
    # one of two candidates, the other one is only suggested, never linked silently.
    all_by_number = _matters_by_file_number(session, exact_numbers)
    if len(all_by_number) == 1 and all_by_number[0] not in excluded:
        return LinkCandidate(all_by_number[0], LinkMethod.FILE_NUMBER, auto=True)

    all_by_sender = _matters_of_sender(session, sender_address(item.sender))
    if len(all_by_sender) == 1 and all_by_sender[0] not in excluded:
        return LinkCandidate(all_by_sender[0], LinkMethod.CLIENT_EMAIL, auto=True)

    by_number = [m for m in all_by_number if m not in excluded]
    by_sender = [m for m in all_by_sender if m not in excluded]
    by_ai_number = [m for m in _matters_by_file_number(session, ai_numbers) if m not in excluded]
    if len(by_ai_number) == 1:
        return LinkCandidate(by_ai_number[0], LinkMethod.FILE_NUMBER, auto=False)
    # Several open matters share the number found by the pack: suggest one if the sender
    # or the lawyer's earlier rejections narrow it down.
    common = [m for m in by_number if m in by_sender]
    if len(common) == 1:
        return LinkCandidate(common[0], LinkMethod.FILE_NUMBER, auto=False)
    if len(by_number) == 1:
        return LinkCandidate(by_number[0], LinkMethod.FILE_NUMBER, auto=False)
    if by_sender:
        return LinkCandidate(by_sender[0], LinkMethod.CLIENT_EMAIL, auto=False)
    return None
