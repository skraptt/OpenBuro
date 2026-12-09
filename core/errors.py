"""Domain errors raised by services and mapped to HTTP status codes by the API."""


class DomainError(Exception):
    """Base class for expected, user-facing failures."""


class NotFoundError(DomainError):
    def __init__(self, entity: str, entity_id: object) -> None:
        super().__init__(f"{entity} {entity_id} not found")
        self.entity = entity
        self.entity_id = entity_id


class ConflictError(DomainError):
    """The request is valid but conflicts with the current state (e.g. approving twice)."""


class ForbiddenError(DomainError):
    """The actor may not perform this action (e.g. an AI trying to approve its own proposal)."""


class UnsupportedMediaError(DomainError):
    """An uploaded file has a type the system cannot take in."""


class AIUnavailableError(DomainError):
    """The assistant cannot answer now: AI is off, misconfigured, declined or unreachable."""

    def __init__(self, reason: str) -> None:
        # One of: "off", "refused", "failed". Shown to the user as a translated message.
        super().__init__(f"the AI assistant is not available ({reason})")
        self.reason = reason
