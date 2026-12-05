"""Small helpers shared by the per-domain Pydantic schemas."""

from typing import Any, ClassVar, Self

from pydantic import BaseModel, model_validator


def changed_fields(update: BaseModel) -> dict[str, Any]:
    """Fields the client actually sent in a PATCH body (unset fields are left alone)."""
    return update.model_dump(exclude_unset=True)


class PatchModel(BaseModel):
    """Base for PATCH bodies: every field is optional, but required columns may not be nulled."""

    required_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _no_null_required(self) -> Self:
        nulled = sorted(
            f for f in self.required_fields & self.model_fields_set if getattr(self, f) is None
        )
        if nulled:
            raise ValueError(f"fields cannot be null: {', '.join(nulled)}")
        return self
