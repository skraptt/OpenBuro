# OpenBüro

Open-source, self-hosted AI office assistant for small law firms.

OpenBüro sorts incoming mail and official notifications, links them to
matters, tracks procedural deadlines and proposes tasks and draft replies.
The lawyer always decides: nothing legally relevant is sent or filed
without explicit approval.

- **Self-hosted first:** client data stays on the firm's own server.
- **Jurisdiction packs:** a country-neutral core plus pluggable packs
  (Turkey first, Germany next).
- **License:** AGPL-3.0 (core).

> **Status:** early development (milestone M4: web interface for the office network).
> Not usable in production yet.

See [CLAUDE.md](CLAUDE.md) for the vision and milestone plan,
[docs/architecture.md](docs/architecture.md) for what exists now, and
[docs/writing-a-pack.md](docs/writing-a-pack.md) for jurisdiction packs.

## Running

```bash
cp .env.example .env   # then set POSTGRES_PASSWORD, OPENBURO_SECRET_KEY, OPENBURO_SITE_ADDRESS
docker compose up -d --build
```

Then open `https://openburo.internal` from any office computer. Before that:
1. Point that name to the server, in the office router or in each computer's hosts file.
2. Install the office certificate once on each device (`scripts/export-root-cert.sh`).

[docs/https.md](docs/https.md) explains both steps, with instructions for Windows,
macOS, Linux, iPhone and Android.

The first visit creates the first account, then sets up two-factor login with an
authenticator app (see
[docs/architecture.md](docs/architecture.md#login-and-permissions-m4)). The interface is in
Turkish, German and English; the JSON API is documented at `/docs`.

The `worker` service reads the firm's mailbox (read-only, `OPENBURO_IMAP_*`) and runs
every incoming item through the pipeline. AI is off by default; see `.env.example` for a
local model (`docker compose --profile ollama up`) or an external provider, which needs
an explicit opt-in. Details: [docs/architecture.md](docs/architecture.md).

Calls can be written down as call notes, and voicemails (e-mailed by the phone
system, or uploaded) are transcribed on the firm's own server if switched on: see
[docs/phone.md](docs/phone.md).

Backups (encrypted, nightly), restoring and updating: [docs/operations.md](docs/operations.md).
Set `OPENBURO_BACKUP_PASSPHRASE` before going live.

## Adding a country

```bash
uv run python -m core.packs.scaffold xx --name "Exampleland" --country XX --language xx --timezone Europe/Example
```

This creates a pack skeleton. [docs/writing-a-pack.md](docs/writing-a-pack.md) walks
through the rest: holidays, deadline rules with sources and examples, counting, and
verification by a lawyer of that country.

## Development

Requires [uv](https://docs.astral.sh/uv/) and a PostgreSQL 16 database for tests.

```bash
uv sync
export OPENBURO_TEST_DATABASE_URL=postgresql+psycopg://openburo:openburo@localhost:5432/openburo_test
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy core packs tests scripts
```

The test database is wiped on every run: use a dedicated one.
