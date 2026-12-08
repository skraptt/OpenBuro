import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import text

from core.api.deps import CurrentUser, PacksDep, PageDep, SessionDep
from core.audit import service as audit_service
from core.audit.models import AuditEvent
from core.audit.schemas import AuditEventRead
from core.errors import NotFoundError
from core.packs.interface import DeadlineRule, Holiday
from core.users.models import UserRole

public = APIRouter(tags=["system"])
router = APIRouter(tags=["system"])


@public.get("/health")
def health(session: SessionDep) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/packs")
def list_packs(packs: PacksDep) -> list[dict[str, Any]]:
    return [
        {
            **loaded.manifest.model_dump(exclude={"entrypoint"}),
            "sources": [s.model_dump() for s in loaded.pack.sources()],
            "deadline_rules": len(loaded.pack.deadline_rules()),
        }
        for loaded in packs.values()
    ]


@router.get("/packs/{pack_id}/rules", response_model=list[DeadlineRule])
def list_rules(pack_id: str, packs: PacksDep) -> list[DeadlineRule]:
    if pack_id not in packs:
        raise NotFoundError("pack", pack_id)
    return packs[pack_id].pack.deadline_rules()


@router.get("/packs/{pack_id}/holidays", response_model=list[Holiday])
def list_holidays(
    pack_id: str, packs: PacksDep, year: Annotated[int, Query(ge=2000, le=2100)]
) -> list[Holiday]:
    if pack_id not in packs:
        raise NotFoundError("pack", pack_id)
    return packs[pack_id].pack.holidays(year)


@router.get("/audit", response_model=list[AuditEventRead], tags=["audit"])
def list_audit_events(
    session: SessionDep,
    page: PageDep,
    user: CurrentUser,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
) -> list[AuditEvent]:
    if not (user.is_admin or user.role is UserRole.LAWYER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only lawyers and admins see the audit log")
    return audit_service.list_events(
        session,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=page.limit,
        offset=page.offset,
    )
