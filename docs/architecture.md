# Architecture (M1)

See CLAUDE.md §3 for the target picture. This page describes what exists now.

## Layout

| Path | Contents |
|---|---|
| `core/db.py` | SQLAlchemy base, engine, session, `str_enum` helper |
| `core/<domain>/models.py` | Tables: `users`, `clients`, `matters`, `inbound_items`, `tasks`, `deadlines`, `audit_events` |
| `core/<domain>/schemas.py` | Pydantic request/response models |
| `core/<domain>/service.py` | Domain logic. Takes a `Session` and an `Actor`, commits explicitly, never touches HTTP |
| `core/proposals.py` | The approval lifecycle shared by tasks and deadlines |
| `core/audit/` | Append-only audit log |
| `core/packs/` | Jurisdiction pack interface, manifest and loader |
| `core/api/` | FastAPI app, dependencies and routers (thin: parse, call service, return) |
| `packs/<id>/` | Jurisdiction packs |
| `migrations/` | Alembic migrations |

Services raise `NotFoundError` (404), `ConflictError` (409) and `ForbiddenError` (403)
from `core/errors.py`; the app maps them to HTTP responses.

## "AI proposes, the lawyer decides"

Tasks and deadlines share a lifecycle (`core/proposals.py`):

```
proposed ──approve──▶ approved ──complete──▶ done
    └─────reject────▶ rejected
```

- A user creating a record directly has already decided: it starts `approved`.
- Records created by the AI or the system (or by a user with `propose: true`) start `proposed`.
- Only a human user can approve, reject or complete. An `Actor.ai(...)` gets `ForbiddenError`.
- `rejected` and `done` are final: such records can no longer be edited.

## Audit log

Every change goes through `core.audit.service.record`, inside the same transaction as the
change itself. An event stores who (`actor_kind`, `actor_user_id`), what (`action`,
`entity_type`, `entity_id`), when, and which LLM (`model`) when an AI was involved.

- The database rejects `UPDATE`, `DELETE` and `TRUNCATE` on `audit_events` (trigger in
  migration `0001`). This protects against application bugs, not against a database superuser.
- A user who appears in the audit log cannot be deleted (FK `RESTRICT`); deactivate instead.
- Audit details record *which* fields changed, not their values, so no personal data is
  written to a table that can never be erased. Exception: a moved deadline keeps both dates.

## Authentication

M1 has none. The `X-OpenBuro-User` header names the acting user for the audit log only.
It is not a security boundary: docker-compose binds the API to `127.0.0.1`. Login and
role-based permissions arrive with the web UI (M4). The first user can be created without
the header and must be an admin; after that only admins add users.
