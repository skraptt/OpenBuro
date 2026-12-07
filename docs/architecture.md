# Architecture (M2)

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
| `core/channels/email/` | E-mail parsing and read-only IMAP polling |
| `core/inbound/` | Ingest (normalize), text extraction, linking, the pipeline |
| `core/ai/` | Provider layer (Anthropic, OpenAI-compatible, fake), redaction, classification prompt |
| `core/storage.py` | Attachment storage on the firm's own disk |
| `core/worker.py` | Background worker: `python -m core.worker` |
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

## Inbound pipeline (M2)

```
IMAP (read-only) ─┐
POST /inbound/upload ─┼─▶ ingest ─▶ inbound_items (status new) ─▶ worker ─▶ classify ─▶ link ─▶ act
POST /inbound ────┘    normalize                                      (AI, optional)
```

**Ingest** (`core/inbound/ingest.py`) stores the raw message (`original.eml`) and every
attachment under `OPENBURO_STORAGE_DIR`, extracts text from PDFs that have a text layer
(scanned PDFs get `text_status: no_text`; OCR is a later milestone) and keeps the
conversation headers (`message_id`, `in_reply_to`, `references`). The unique index on
`(channel, source, external_id)` makes ingest idempotent; `external_id` is the
Message-ID, or a SHA-256 of the content when there is none. An uploaded `.eml` whose
Message-ID already came in through any channel is refused (409). The reverse is not
checked on purpose: mail from the mailbox is always stored, so a forged or earlier upload
cannot suppress it. Uploads are recognized as PDF by their content, not by name or type.

**IMAP** (`core/channels/email/imap.py`) opens the folder with `EXAMINE` and fetches with
`BODY.PEEK[]`: the mailbox is never changed. `mailbox_cursors` stores UIDVALIDITY and the
last UID; when UIDVALIDITY changes the folder is read again and the index drops duplicates.
A message that cannot be stored (e.g. a database error on its content) does not block
the ones after it: its raw message is kept as a `failed` item with no parsed fields and
the cursor moves on. Files are removed again when their database row cannot be written.
NUL characters, which PostgreSQL rejects, are stripped from text on the way in.

**Worker** (`core/worker.py`) claims one pending item at a time (`processed_at IS NULL`,
`FOR UPDATE SKIP LOCKED`), so several workers can run. The pipeline runs inside a
savepoint: on error nothing of the attempt is kept, `attempts` grows, `next_attempt_at`
backs off exponentially (30 s … 6 h) and after `OPENBURO_WORKER_MAX_ATTEMPTS` the item
becomes `failed`. `last_error` holds the error type (and our own message for AI and
storage errors); logs carry ids and error types only, never content. The database engine
uses `hide_parameters`, so a database error never copies values into a log.
`POST /inbound/{id}/reprocess` queues an item again.

**Classify** (`core/inbound/pipeline.py`, `core/ai/classify.py`): every loaded pack's
`classify_hints` runs first. With an AI provider configured, the model gets the
pseudonymized item plus those hints and returns category, confidence, summary, file
numbers, deadline sentences (with a date only if one is written; nothing is computed:
that is M3) and up to three suggested actions. Without a provider, or when the model
declines, the classification is left to the lawyer.

**Link** (`core/inbound/linking.py`):

| Match | Result |
|---|---|
| Reply to a message already linked to a matter | linked (`thread`) |
| Pack-found file number, exactly one open matter | linked (`file_number`) |
| Sender is a client with exactly one open matter | linked (`client_email`) |
| AI-found file number, exactly one open matter | suggestion |
| Sender is a client with several open matters | suggestion (most recently updated) |

"Exactly one" counts the matters a lawyer rejected for this item too: after rejecting
one of two candidates, the other is suggested, never linked automatically.

Automatic links are audited (`inbound.link.auto`) and can be undone with
`POST /inbound/{id}/link/reject`; a suggestion is confirmed or rejected with
`/link/confirm` or `/link/reject`. Rejected matters are remembered and not suggested again.
A link made by hand (`PATCH /inbound/{id}`) is never touched by the pipeline.

**Act**: suggested actions become tasks with status `proposed` and origin `ai`
(see the proposal lifecycle above). Spam gets a label, no tasks; archiving stays manual.
Nothing is ever sent.

## AI and confidentiality

- `OPENBURO_AI_PROVIDER=none` is the default. `ollama` (or any OpenAI-compatible server
  the firm runs) keeps data in-house. `anthropic` and `openai` are external services and
  additionally need `OPENBURO_AI_ALLOW_EXTERNAL=true`; without it the worker refuses to start.
- Before a model call, `core/ai/redact.py` replaces e-mail addresses, IBANs, phone numbers,
  pack patterns (TR: T.C. Kimlik No with check digits, Turkish phone numbers) and the
  names of the firm's clients with placeholders, and restores them in the answer. The
  mapping lives in memory for one call only. `OPENBURO_AI_REDACT=false` turns this off.
- Anthropic calls use structured outputs, low effort, and server-side refusal fallback
  (`fallbacks: "default"`): if the model declines a benign request, the API retries it on
  a fallback model; the audit log records which model actually answered.
- Audit events: `inbound.receive` (system), `inbound.classify` (ai: provider, model, prompt
  version, whether redaction ran and how many values per kind, token counts),
  `inbound.classify.refused`, `inbound.link.auto|suggest|confirm|reject`, `task.create`
  (ai), `inbound.process`, `inbound.failed`. No message content is written to the log.
- `uv run python -m scripts.eval_classify` measures a real provider on the labelled synthetic set in
  `eval/`. It asks before sending anything; it is never run in CI.
