# CLAUDE.md — OpenBüro (working name)

> Open-source, self-hosted AI office assistant for small law firms.
> A jurisdiction-neutral **core** plus pluggable **jurisdiction packs** (Turkey first, Germany next).

---

## 1. Vision

Small law firms (1–10 lawyers) lose hours every day on operational work: sorting email, checking official notifications (UYAP / e-Tebligat, beA), tracking deadlines, answering the phone. Commercial tools are expensive, closed, US-centric and send client data to third parties.

OpenBüro is:
- **Open source** (license: AGPL-3.0 for the core, packs may choose Apache-2.0)
- **Self-hosted first**: client data never has to leave the firm's own server
- **Modular**: the core does the general office work; each country adds its own pack
- **AI-assisted, human-in-control**: AI proposes, the lawyer confirms. Nothing legally relevant is sent or filed without explicit approval.

## 2. Non-goals (for now)

- Not a full practice-management / billing system (integrate with existing ones later, e.g. j-lawyer in Germany)
- No automatic sending of filings or emails to courts/clients without human approval
- No legal advice to end clients
- Phone/voice agent is **phase 4**, not MVP

## 3. Architecture

```
                ┌─────────────────────────────────────────┐
 Channels  ───▶ │  Inbound Engine                          │
 (email, pack   │  normalize → classify → link → act       │
  sources,      └───────────────┬─────────────────────────┘
  uploads,                      │ InboundItem
  phone notes)                  ▼
                ┌─────────────────────────────────────────┐
                │  Core services                           │
                │  • Matters & clients (light)             │
                │  • Deadline engine (rules from packs)    │
                │  • Tasks & calendar                      │
                │  • AI assistant (summaries, drafts, Q&A) │
                │  • Audit log + permissions               │
                └───────────────┬─────────────────────────┘
                                │ Pack interface
          ┌─────────────────────┼──────────────────────┐
          ▼                     ▼                      ▼
   packs/tr (Türkiye)    packs/de (Deutschland)   packs/<xx> (community)
   UYAP/e-Tebligat,      beA, ZPO deadlines,      ...
   HMK/İİK/CMK rules,    Bundesland holidays
   adli tatil,
   Türk Mevzuat MCP
```

### Core principle: everything is an `InboundItem`
Whatever arrives (email, official notification, uploaded PDF, phone note) is converted into one format, then goes through the same pipeline:

1. **Normalize**: extract text (incl. OCR), sender, date, attachments
2. **Classify**: new client inquiry / existing matter / contains deadline / court or authority notice / spam / other
3. **Link**: match to a matter (file number, party names, sender)
4. **Act**: propose tasks, deadlines and a draft reply → lawyer approves

## 4. Tech stack (default, can be revisited)

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, PostgreSQL, Alembic
- **Jobs/queues:** a simple worker (e.g. arq or Celery with Redis)
- **AI:** provider-agnostic LLM layer (Anthropic, OpenAI, or local models via Ollama). Configurable per firm.
- **Packs:** implemented as **MCP servers** plus a small Python adapter (see §6)
- **Frontend (phase 2):** minimal web UI (Next.js or simple server-rendered templates)
- **Deployment:** Docker Compose, single `docker compose up` for a small firm
- **Tests:** pytest, with fixture emails/notifications per pack

## 5. Repository layout

```
openburo/
├── CLAUDE.md
├── README.md
├── docker-compose.yml
├── core/
│   ├── inbound/          # normalize, classify, link, act
│   ├── channels/         # email (IMAP/SMTP), upload, phone-notes
│   ├── matters/          # clients, matters, parties, conflict check
│   ├── deadlines/        # generic deadline engine (rules come from packs)
│   ├── tasks/
│   ├── ai/               # LLM provider layer, prompts, redaction
│   ├── audit/            # append-only audit log
│   ├── packs/            # pack loader + interface definitions
│   └── api/              # FastAPI routers
├── packs/
│   ├── tr/               # Turkey pack (first)
│   └── de/               # Germany pack (later)
├── tests/
└── docs/
    ├── architecture.md
    └── writing-a-pack.md
```

## 6. Jurisdiction pack interface

Every pack must provide:

| Component | Purpose |
|---|---|
| `manifest.yaml` | id, country, languages, version, maintainer |
| `sources` | Official channels that deliver documents (e.g. UYAP, e-Tebligat/KEP, beA) → produce `InboundItem`s |
| `deadline_rules` | How procedural deadlines are computed (start event, length, counting rules, extensions) |
| `calendar` | Public holidays, court holidays (e.g. adli tatil), regional variants |
| `classifiers` | Pack-specific hints: document types, file-number formats, court names |
| `knowledge` | MCP server(s) for legislation / case law (TR: Türk Mevzuat MCP) |
| `templates` | Reply and document templates in the local language |

Sketch (Python):

```python
class JurisdictionPack(Protocol):
    id: str                      # "tr", "de"
    def sources(self) -> list[Source]: ...
    def deadline_rules(self) -> list[DeadlineRule]: ...
    def holidays(self, year: int, region: str | None = None) -> list[Holiday]: ...
    def classify_hints(self, item: InboundItem) -> ClassificationHints: ...
    def knowledge_servers(self) -> list[MCPServerConfig]: ...
```

## 7. Turkey pack (packs/tr) — first target

- **Deadlines:** HMK, İİK, CMK, İYUK common deadlines; tebliğ date → deadline start; adli tatil (20 Temmuz – 31 Ağustos) extension rules; resmi tatiller incl. arife half-days
- **Sources:** e-Tebligat / KEP mailbox (preferred, mail-based) and UYAP
- **Knowledge:** connect Türk Mevzuat MCP (and later Türk Marka MCP)
- **⚠️ Open legal question:** automated access to UYAP Avukat Portalı. Check terms of use and e-signature requirements **before** writing any scraper. Prefer official/mail-based channels. Do not implement UYAP scraping until this is clarified.

## 8. Security & confidentiality (non-negotiable)

- Attorney–client privilege and KVKK / GDPR apply to everything.
- Default to self-hosting; external LLM calls must be **opt-in per firm**, with optional redaction/pseudonymization before sending.
- Encrypt data at rest; secrets only via environment variables, never in the repo.
- Every AI action and every outbound message is written to the audit log (who, what, when, which model).
- No real client data in tests or fixtures — synthetic data only.

## 9. Milestones

1. **M1 – Core skeleton:** repo setup, Docker Compose, DB models (Client, Matter, InboundItem, Task, Deadline), pack loader, audit log
2. **M2 – Email channel + inbound pipeline:** IMAP ingest → normalize → LLM classify → link to matter → proposed tasks
3. **M3 – Deadline engine + TR pack v0:** holiday calendar, adli tatil, 5–10 common deadline rules, tests with synthetic tebligat
4. **M4 – Minimal web UI:** inbox view, approve/reject proposals, deadline calendar
5. **M5 – AI assistant:** matter summaries, draft replies, Türk Mevzuat MCP integration
6. **M6 – Phone module:** voice agent for intake and message taking (open-source voice stack)
7. **M7 – DE pack + "writing a pack" guide** for community contributions

## 10. Working agreements for Claude Code

- Work milestone by milestone; propose a short plan before larger changes.
- Write tests alongside code; keep the core free of country-specific logic (it belongs in packs).
- Keep functions small and typed; document public interfaces in `docs/`.
- Ask before adding new dependencies or external services.
- Never commit secrets or real personal data.
