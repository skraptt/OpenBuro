# Architecture (M3)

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
| `core/deadlines/calc.py` | Country-neutral date arithmetic and holiday lookup for deadline rules |
| `core/packs/conformance.py` | Checks every jurisdiction pack must pass (`python -m core.packs.conformance`) |
| `core/packs/scaffold.py` | Skeleton of a new pack (`python -m core.packs.scaffold`, [writing-a-pack.md](writing-a-pack.md)) |
| `core/firm_mcp/` | MCP server for the firm's data at `/mcp` (opt-in, personal tokens, proposals only; [assistant.md](assistant.md)) |
| `core/apitokens/` | Personal access tokens (SHA-256 stored, scopes, expiry) |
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

## Web interface (M4)

`core/web/`: HTML pages rendered on the server (Jinja2) with a little HTMX, mounted on the
same FastAPI app. There is no Node.js, no build step and no external asset (HTMX 2.0.4 is
vendored under `core/web/static/vendor/`, 0BSD).

| Path | Page |
|---|---|
| `/setup`, `/login`, `/2fa`, `/enrol`, `/password` | first-run setup and the login steps |
| `/inbox` | items by tab (open / new / classified / linked / failed / archive); HTMX swaps the list |
| `/inbox/{id}` | text, files, pack findings, matter link and suggestion, proposals, actions |
| `/inbox/{id}/files/{n}` | download of an attachment or the original `.eml` (audited) |
| `/approvals` | proposed deadlines (earliest first) and tasks; tasks are approved or rejected in place |
| `/approvals/deadline/{id}` | due date, steps and warnings. Lawyers can recompute from the real service date, then approve, reject or mark done. |
| `/calendar?month=YYYY-MM` | month grid with deadlines, public holidays and the court recess, plus a list of overdue deadlines and those due in the next 14 days. On a phone, a list replaces the grid. |
| `/office/matters`, `/office/clients` | search (name, client, office reference, official file number), create, edit, detail with items, deadlines and tasks. A new client with a similar name shows the existing ones first. |
| `/admin/users` | admins only: add users (one-time password), change role, admin and active flags, set a one-time password, reset two-factor login |
| `/admin/system` | admins only: schema version, mailbox last check, waiting and failed items, AI provider, cookie, two-factor coverage, free disk space, packs with their lawyer-verified rules. No secret is ever shown. |
| `/admin/audit` | admins only: the audit log, filterable by record type |

The JSON API keeps `/matters`, `/clients`, `/deadlines` and `/tasks`, so the pages live
under `/office/` and `/approvals/`. A test checks that the API paths still answer JSON.

**Security**
- **Content-Security-Policy:** `'self'` only, no inline scripts or styles, no frames.
  HTMX runs without eval, without inline styles and without script tags in swapped
  content.
- **Same-origin check:** every unsafe request whose `Origin` is another site, or
  `null`, is refused. `Referrer-Policy: same-origin` makes browsers send the origin on
  form posts.
- **CSRF:** forms carry `csrf_token`, and HTMX sends `X-CSRF-Token`.
- **Mail and files:** mail is always shown as plain text and auto-escaped. Downloads
  are attachments with a `sandbox` CSP, never rendered in the page.
- **Caching:** pages are `Cache-Control: no-store`.

**Languages:** Türkçe, Deutsch and English (`core/web/locales/*.json`). The language
comes, in this order, from the user's own choice, a cookie, the browser, then
`OPENBURO_DEFAULT_LANGUAGE`. Dates are shown in the language's format and times in
`OPENBURO_TIMEZONE`. Texts from jurisdiction packs (deadline steps and warnings) stay in
the pack's language. `tests/test_web_i18n.py` fails if a key used in a template is
missing in any language.

**Tests**
- `tests/test_web.py` (in process) covers the login steps, CSRF, cross-site posts,
  headers, escaping, the inbox and the item actions.
- `tests/test_web_browser.py` runs a real Chromium (Playwright) against a server
  process: setup, two-factor enrolment, inbox, HTMX tabs, archive, logout. It fails on
  any console error, CSP violations included.
- Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to use an installed Chromium, and
  `OPENBURO_SCREENSHOTS=<dir>` to keep screenshots.

## Login and permissions (M4)

Everything except `GET /health` and the `/auth/*` endpoints needs a full login. A full
login is a password **and** a second factor (`core/auth/`):

| Step | Endpoint | Session stage afterwards |
|---|---|---|
| First run only: create the first user, an admin | `POST /auth/setup` | `enrol` |
| Password | `POST /auth/login` | `password`, or `enrol` if 2FA is not set up |
| Set up 2FA: QR code, then the first code; 10 one-time recovery codes are shown once | `POST /auth/enrol/start`, `/auth/enrol/confirm` | `full` |
| Code from the authenticator app, or a recovery code | `POST /auth/totp` or `/auth/recovery` | `full` |
| Current state and the CSRF token | `GET /auth/state` | |
| Change own password | `POST /auth/password` | |
| Log out | `POST /auth/logout` | |

**Passwords and secrets**
- Passwords are hashed with argon2 and must be at least 12 characters.
- An unknown e-mail address is answered exactly like a wrong password (same message,
  same hashing time).
- TOTP secrets are encrypted at rest with a key derived from `OPENBURO_SECRET_KEY`. The
  API refuses to start without it.
- A TOTP code is accepted once only (the last time step is stored), with ±30 s of clock
  drift.
- Recovery codes are stored as SHA-256 hashes.

**Sessions**
- The cookie (`openburo_session`) is `HttpOnly`, `SameSite=Strict` and `Secure` (unless
  `OPENBURO_COOKIE_SECURE=false` for local development). It holds a random token; the
  database keeps only its SHA-256.
- A session ends after `OPENBURO_SESSION_IDLE_MINUTES` without activity (30) or after
  `OPENBURO_SESSION_MAX_HOURS` (12).
- Logging out, changing the password, deactivating a user and resetting their 2FA all
  revoke sessions.
- Every request that changes something must send the session's CSRF token: the
  `X-CSRF-Token` header, or a `csrf_token` form field.

**Brute force**
- After `OPENBURO_LOGIN_MAX_FAILURES` wrong passwords or codes (5), the account is locked
  for `OPENBURO_LOGIN_LOCK_MINUTES` (15).
- Per IP address, at most `OPENBURO_LOGIN_IP_LIMIT` login attempts per 10 minutes (30);
  after that the answer is 429.

Every step is in the audit log (`auth.*`), never a password or a code.

**Roles.** `role` is `lawyer` or `staff`; `is_admin` is a separate flag, so a lawyer can
be an admin.

| Action | Lawyer | Staff | Admin flag |
|---|---|---|---|
| Read everything, link items, reprocess, upload | ✓ | ✓ | (per role) |
| Create, approve and reject tasks | ✓ | ✓ | (per role) |
| Create deadlines | ✓ | only as proposals | (per role) |
| **Approve, reject, complete or change deadlines** | ✓ | – | (per role) |
| Audit log | ✓ | – | ✓ |
| Add or change users, set one-time passwords, reset 2FA | – | – | ✓ |

The deadline rules are enforced twice: in the API (`LawyerDep`) and in
`core/deadlines/service.py`. A user created by an admin with an `initial_password` must
change it before doing anything else. The last active admin cannot lose admin rights or
be deactivated.

Migration 0005 turns the old `admin` role into `staff` with `is_admin`. An admin who is a
lawyer must be switched to the `lawyer` role by hand.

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

## AI assistant (M5)

`core/assistant/` builds on the same provider layer, opt-in and redaction as the
classifier. Everything it writes is a proposal for a lawyer to check.

**Matter summary** (`POST /matters/{id}/summary`, or the button on the matter page)
- **Input:** the matter's facts, its open deadlines and tasks, and its 40 most recent
  items, oldest first, numbered `[1]`, `[2]`, ... Each item is capped; so is the total.
- **Output:** overview, facts with the items they come from, parties, stage, open
  points and next steps, in the user's interface language.
- **Deadlines:** the model is given the deadlines as facts and told never to compute
  one. Proposed deadlines are marked as such.
- **Redaction:** before sending, the pack patterns and the names of all clients are
  replaced by placeholders; the stored answer has the names put back.
- **Storage:** each summary is stored in `matter_summaries` with the model, the
  language and the items it saw. A newer item marks it as out of date.
- **Audit:** `ai.matter_summary` is written with the actor kind `ai`, the model and the
  requesting user. The detail has counts only: items, placeholders per kind and
  tokens, never content. Failures are written as `.refused` / `.failed`.
- **Errors:** with AI off, unsafe settings (an external provider without the opt-in)
  or an unreachable model, the API answers 503 and the page says why. The rest of
  OpenBüro keeps working.

**Reply drafts** (`POST /inbound/{id}/reply-drafts`, or the card on the item page)
- **Input:** the incoming message, its matter (title, client, file numbers, open
  deadlines) and the lawyer's optional instruction.
- **Language:** by default the language of the incoming message; tr, de or en on
  request.
- **Output:** a subject, a body ending in `[SIGNATURE]`, and notes on what to check
  before sending. Gaps the model could not fill are written as `[DATE]`,
  `[AMOUNT]`, ...
- **Same rules as the summary:** redaction, deadlines only as given, items treated as
  data, audit `ai.reply_draft`.
- **Afterwards:** the lawyer edits the draft (`reply_draft.update`), copies it, or
  downloads it as an `.eml` file (`reply_draft.download`). The file has `X-Unsent: 1`,
  so Outlook opens it as a new message; it is addressed to the sender, with
  `In-Reply-To` and `References` set.
- **OpenBüro never sends mail.** Line breaks in the subject are removed, so a model
  cannot add headers such as `Bcc`.

**Questions about a matter** (`POST /matters/{id}/questions`, or the box on the matter
page). The model gets the same redacted records as the summary, plus the question. It
may then call the tools of the packs' knowledge servers (MCP over Streamable HTTP,
`core/assistant/knowledge.py`) for up to 6 turns before answering with citations.
Providers implement `LLMProvider.chat` for this: one turn with optional tool calls.
For Anthropic, the assistant content is echoed back unchanged, thinking blocks
included, and the blocks a mid-output fallback requires are left out. Details and
configuration: [assistant.md](assistant.md).

## Phone (M6)

**Call notes.** A person writes down a call on *Inbox → Call note*
(`POST /inbound/phone-notes`). It becomes an inbound item with channel `phone_note`;
the sender is "name (number)" and the note is the text. It then goes through the same
pipeline as mail: classification, a link by file number or a suggestion, and
proposals.

`extracted.phone_note` keeps the call's facts: caller, number, callback, urgent.
Processing and reprocessing keep this key, as they keep the rejected matter
suggestions. Urgent notes are marked in the inbox.

If the caller asked to be called back, a callback task is created at once. It is
approved, not proposed: the person taking the call decided it.

**Voicemails.** Recordings are recognised by their content (`extract.audio_type`) and
marked `audio`, whether they come as mail attachments or uploads. Before
classification, `pipeline.transcribe_recordings` turns them into text with the local
transcriber (`core/channels/phone/transcribe.py`, faster-whisper, the optional `voice`
extra). The text is appended to `attachment_text`, so hints, linking and the AI see
it. `extracted.transcript` keeps only metadata: language, length, model, errors.

A bad recording is marked `error` and the item continues. An unavailable model raises,
so the worker retries the item later. Setup: [phone.md](phone.md).

## Backups (operations)

`core/ops/backup.py` (the `backup` service) writes one encrypted file per night: a
`pg_dump` of the database, the storage directory, Caddy's CA and `.env`, plus a manifest
with row counts per table. `core/ops/crypto.py` encrypts the stream in 1 MiB chunks with
AES-256-GCM. The key comes from a passphrase via scrypt, and each chunk's index and a
last-chunk flag are authenticated, so a truncated or reordered file is rejected.
Connection settings reach `pg_dump` through `PG*` environment variables, never the
command line. A restore is judged by the row counts, which `verify` checks in a
throwaway database. Each run is recorded in the audit log (`system.backup`,
`system.backup.failed`, `system.restore`) without content, and the system status page
reads the newest one. Procedures: [operations.md](operations.md).

## Deadline engine (M3)

Packs own the counting rules; the core only stores and audits the result.
`JurisdictionPack.compute_deadline(rule_id, trigger_date, context)` returns a
`DeadlineComputation`:
- the due date;
- `steps`: each step of the calculation, in the pack's language;
- `warnings`: every assumption and open legal question.

`core/deadlines/calc.py` provides the shared arithmetic: period end with month-end
clamping, and a holiday and court-recess calendar.

**Rule: when the law or the case law leaves room, the pack returns the EARLIER date and
says so in a warning.** The system never quietly picks the later reading. Every computed
deadline keeps its `computation` (steps and warnings) on the record, so the lawyer can
check how the date was reached.

| Endpoint | What it does |
|---|---|
| `GET /packs/{id}/rules` | the pack's rules, each with its article |
| `GET /packs/{id}/holidays?year=` | public holidays, half days, court recess |
| `POST /deadlines/compute` | preview a computation; nothing is stored |
| `POST /deadlines/from-rule` | compute and store; approved if a lawyer creates it directly, `proposed` with `propose: true` |
| `POST /deadlines/{id}/recompute` | compute a stored deadline again from the real trigger date (lawyers only); the status does not change |

`Matter.court_recess_exempt` marks matters that are not subject to the court recess
(TR: HMK m. 103 matters, detained defendants). The flag is passed to the pack as
`DeadlineContext.court_recess_exempt`; a request can override it.

**From inbound items.** For an official notice, a pack can name the rules it probably
starts (`ClassificationHints.suggested_rule_ids`) and estimate the date of service
(`estimate_service_date`). With both, the pipeline creates a `proposed` deadline:
- its origin is `system`;
- `computation.trigger_estimated` is `true`;
- the estimate's explanation is the first warning.

Reprocessing does not duplicate proposals. Spam gets none. When the date of service is
unknown (e.g. an upload) only the rule suggestion is recorded in `extracted`, and the
lawyer computes the deadline with the real date.

**Confirming the service date.** A deadline with `trigger_estimated` cannot be approved:
`approve` answers 409. A lawyer first recomputes it with the date on the proof of
service, or with the same date if the estimate was right. Recomputing:
- clears the estimate and keeps the computation context, e.g. the court-recess choice;
- stores the previous dates in `computation.recomputed_from`;
- writes `deadline.recompute` to the audit log, with both trigger dates and both due
  dates.

The deadline stays `proposed`, so the lawyer approves the new date with it in view.

### Türkiye (packs/tr)

- **Rules** (`packs/tr/deadlines.py`), each checked against mevzuat.gov.tr (text dated
  29.10.2026):

  | Law | Rules |
  |---|---|
  | HMK | cevap (m. 127), bilirkişi raporuna itiraz (m. 281), istinaf (m. 345), temyiz (m. 361) |
  | İİK | ödeme emrine itiraz (m. 62) |
  | CMK | istinaf (m. 273), temyiz (m. 291) |
  | İYUK | dava açma (m. 7, 60 / 30 days), istinaf (m. 45), temyiz (m. 46) |

- **Counting.** HMK m. 92, İİK m. 19, CMK m. 39 and İYUK m. 8 all count the same way.
  A last day on a holiday or a Sunday moves to the next day.
- **Court recess**, applied only when the period ends inside it:

  | Law | Rule |
  |---|---|
  | HMK | m. 104: + 1 week after 31 Ağustos |
  | CMK | m. 331/4: + 3 days |
  | İYUK | m. 8/3: + 7 days; the earlier of two possible readings, with a warning |
  | İİK | no extension, with a warning |

- **Left to the lawyer**, with the earlier date and a warning:
  - a last day on a Saturday or on a half day (arife);
  - the CMK "süreler işlemez" reading;
  - HMK m. 103 exceptions when the matter is not flagged.
- **Calendar** (`packs/tr/calendar.py`):
  - fixed holidays from 2429 s. K., and the 28 Ekim half day;
  - adli tatil, 20 Temmuz – 31 Ağustos;
  - religious holidays from `packs/tr/data/religious_holidays.yaml`.

  That file is **empty on purpose**. The dates must come from Diyanet, not from memory,
  and a lawyer fills in `verified_by`. Until then every computation warns that the year
  has no holiday data. A missing holiday can only make a date earlier, never later.
- **Service date estimate.** For a notice received by e-mail, the estimate is the e-mail's
  date in Türkiye + 5 days (E-Tebligat Yön. m. 9/6). It is marked TAHMİNİDİR and must be
  checked in UETS. Uploads get no estimate.

## Several jurisdictions

The core knows no country. Everything national lives in a pack (see
`docs/writing-a-pack.md`):
- counting rules, holidays and court recess, rules and their sources;
- file number formats (`normalize_file_number`) and court names;
- national personal data patterns;
- how a document was served (`estimate_service_date`).

A firm can load several packs:
- a matter's `pack_id` decides which pack handles it;
- file numbers are only compared within one jurisdiction;
- an unlinked notice claimed by more than one pack gets no automatic deadline;
- `Matter.court` and `Matter.region` carry what regional rules need.

Pack manifests declare `interface_version` and a `timezone`. Rules carry `source_url`,
hand-computed `examples` and `verified_by`. Every pack must pass
`core.packs.conformance`. Packs can live in other repositories (Apache-2.0 allowed) and
are loaded from `OPENBURO_PACKS_DIR`.

**Process for a new country.**
1. A lawyer of that country becomes the pack maintainer and signs off the rules.
2. Rules are read from an official legal source and cited with its address.
3. Automated access to official channels (UYAP, beA, ...) waits until its legal and
   technical conditions are clear; mail-based channels come first.
4. The data protection law of that country is reviewed: defaults for external AI and
   redaction.
