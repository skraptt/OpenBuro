"""Import every model so ``Base.metadata`` is complete (used by Alembic and tests)."""

from core.apitokens.models import ApiToken
from core.assistant.models import MatterQuestion, MatterSummary, ReplyDraft
from core.audit.models import AuditEvent
from core.auth.models import AuthSession, RecoveryCode
from core.db import Base
from core.deadlines.models import Deadline
from core.inbound.models import InboundItem, MailboxCursor
from core.matters.models import Client, Matter
from core.tasks.models import Task
from core.users.models import User

__all__ = [
    "ApiToken",
    "AuditEvent",
    "AuthSession",
    "Base",
    "Client",
    "Deadline",
    "InboundItem",
    "MailboxCursor",
    "Matter",
    "MatterQuestion",
    "MatterSummary",
    "RecoveryCode",
    "ReplyDraft",
    "Task",
    "User",
]
