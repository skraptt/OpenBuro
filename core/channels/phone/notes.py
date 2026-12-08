"""Call notes: a person writes down a phone call; it becomes an inbound item.

The note goes through the same pipeline as mail (classification, matter link,
proposals). Structured facts (caller, number, callback, urgent) are kept in
``extracted["phone_note"]``. If the caller asked to be called back, a callback task
is created at once: the person taking the note decided that, so it is not a proposal.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.audit.service import Actor
from core.inbound.models import Channel, InboundItem
from core.inbound.schemas import InboundItemCreate
from core.inbound.service import create_item
from core.tasks.schemas import TaskCreate
from core.tasks.service import create_task

SOURCE = "phone"


class PhoneNoteCreate(BaseModel):
    caller_name: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=50)
    called_at: datetime
    subject: str = Field(default="", max_length=300)
    note: str = Field(min_length=1, max_length=20_000)
    callback: bool = False
    urgent: bool = False
    matter_id: uuid.UUID | None = None


def _one_line(text: str) -> str:
    return " ".join(text.split())


def sender_of(data: PhoneNoteCreate) -> str | None:
    name, phone = _one_line(data.caller_name), _one_line(data.phone)
    if name and phone:
        return f"{name} ({phone})"
    return name or phone or None


def create_phone_note(
    session: Session,
    data: PhoneNoteCreate,
    actor: Actor,
    *,
    callback_title: str | None = None,
) -> InboundItem:
    """Store the note as an inbound item; optionally create the callback task.

    ``callback_title`` is the task title in the user's language (the web layer
    translates it); without one, no task is created even if ``callback`` is set.
    """
    item = create_item(
        session,
        InboundItemCreate(
            channel=Channel.PHONE_NOTE,
            source=SOURCE,
            sender=sender_of(data),
            subject=_one_line(data.subject) or None,
            received_at=data.called_at,
            body_text=data.note.strip(),
            matter_id=data.matter_id,
        ),
        actor,
    )
    item.extracted = {
        "phone_note": {
            "caller_name": _one_line(data.caller_name) or None,
            "phone": _one_line(data.phone) or None,
            "callback": data.callback,
            "urgent": data.urgent,
        }
    }
    session.commit()
    if data.callback and callback_title:
        create_task(
            session,
            TaskCreate(
                title=callback_title[:500],
                matter_id=data.matter_id,
                inbound_item_id=item.id,
            ),
            actor,
        )
    return item
