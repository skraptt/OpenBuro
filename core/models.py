"""Import every model so ``Base.metadata`` is complete (used by Alembic and tests)."""

from core.audit.models import AuditEvent
from core.db import Base
from core.deadlines.models import Deadline
from core.inbound.models import InboundItem, MailboxCursor
from core.matters.models import Client, Matter
from core.tasks.models import Task
from core.users.models import User

__all__ = [
    "AuditEvent",
    "Base",
    "Client",
    "Deadline",
    "InboundItem",
    "MailboxCursor",
    "Matter",
    "Task",
    "User",
]
