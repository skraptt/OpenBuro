"""Find the matter an inbound item belongs to (link step of the pipeline).

Certain matches are linked automatically (and can be undone by the lawyer):
- thread: the item replies to a message that is already linked to a matter
- file_number: an official file number found by a pack's patterns matches exactly
  one open matter of that jurisdiction (or of no stated jurisdiction)
- client_email: the sender is a client with exactly one open matter

Everything else is at most a suggestion that a lawyer confirms or rejects:
- file numbers that only the AI found (a model can misread or invent them)
- a client with several open matters (the most recently updated one is suggested)
"""

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.utils import parseaddr

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.inbound.models import InboundItem, LinkMethod
from core.matters.models import Client, Matter, MatterStatus

# Turns a file number into a canonical form. Each pack has its own (file number formats
# are national); matters without a pack, and unknown packs, use generic_file_number.
Normalizer = Callable[[str], str]


@dataclass(frozen=True)
class LinkCandidate:
    matter_id: uuid.UUID
    method: LinkMethod
    auto: bool


def generic_file_number(value: str) -> str:
    """Case- and whitespace-insensitive comparison, for any format."""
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


@dataclass(frozen=True)
class FileNumberMatcher:
    """Compares file numbers with the normalizer of each matter's jurisdiction."""

    normalizers: Mapping[str, Normalizer]

    def norms(self, pack_id: str | None) -> list[Normalizer]:
        """A known pack's own normalizer; for no (or an unknown) pack, every candidate."""
        own = self.normalizers.get(pack_id or "")
        return [own] if own else [generic_file_number, *self.normalizers.values()]

    def matters(
        self,
        session: Session,
        numbers: set[str],
        *,
        pack_id: str | None = None,
    ) -> list[uuid.UUID]:
        """Open matters holding one of ``numbers``. With ``pack_id``: only matters of that
        jurisdiction or of none, compared with that pack's normalizer."""
        if not numbers:
            return []
        stmt = select(Matter.id, Matter.pack_id, Matter.file_numbers).where(
            Matter.status == MatterStatus.OPEN, Matter.file_numbers != {}
        )
        if pack_id is not None:
            stmt = stmt.where((Matter.pack_id == pack_id) | Matter.pack_id.is_(None))
        found = []
        for matter_id, matter_pack, file_numbers in session.execute(stmt):
            for norm in self.norms(pack_id if pack_id is not None else matter_pack):
                if {norm(n) for n in numbers} & {norm(str(v)) for v in file_numbers.values()}:
                    found.append(matter_id)
                    break
        return found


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
    exact_numbers: Mapping[str, set[str]],
    ai_numbers: set[str],
    matcher: FileNumberMatcher,
    excluded: frozenset[uuid.UUID] = frozenset(),
) -> LinkCandidate | None:
    """Best matter for ``item``; ``excluded`` are matters a lawyer already rejected.

    ``exact_numbers`` are the file numbers each pack found with its own patterns, keyed
    by pack id; ``ai_numbers`` are the ones a model extracted (only ever a suggestion).
    """
    thread = _thread_match(session, item)
    if thread is not None and thread not in excluded:
        return LinkCandidate(thread, LinkMethod.THREAD, auto=True)

    # "Exactly one" is judged before rejected matters are removed: when a lawyer rejects
    # one of two candidates, the other one is only suggested, never linked silently.
    all_by_number = sorted(
        {
            m
            for pid, nums in exact_numbers.items()
            for m in matcher.matters(session, nums, pack_id=pid)
        }
    )
    if len(all_by_number) == 1 and all_by_number[0] not in excluded:
        return LinkCandidate(all_by_number[0], LinkMethod.FILE_NUMBER, auto=True)

    all_by_sender = _matters_of_sender(session, sender_address(item.sender))
    if len(all_by_sender) == 1 and all_by_sender[0] not in excluded:
        return LinkCandidate(all_by_sender[0], LinkMethod.CLIENT_EMAIL, auto=True)

    by_number = [m for m in all_by_number if m not in excluded]
    by_sender = [m for m in all_by_sender if m not in excluded]
    by_ai_number = [m for m in matcher.matters(session, ai_numbers) if m not in excluded]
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
