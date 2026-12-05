import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import text

from core.api.deps import PacksDep, PageDep, SessionDep
from core.audit import service as audit_service
from core.audit.models import AuditEvent
from core.audit.schemas import AuditEventRead

router = APIRouter(tags=["system"])


@router.get("/health")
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


@router.get("/audit", response_model=list[AuditEventRead], tags=["audit"])
def list_audit_events(
    session: SessionDep,
    page: PageDep,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
) -> list[AuditEvent]:
    return audit_service.list_events(
        session,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=page.limit,
        offset=page.offset,
    )
