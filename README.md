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

> **Status:** early development (milestone M3: deadline engine and Türkiye pack v0).
> Not usable in production yet.

See [CLAUDE.md](CLAUDE.md) for the vision and milestone plan,
[docs/architecture.md](docs/architecture.md) for what exists now, and
[docs/writing-a-pack.md](docs/writing-a-pack.md) for jurisdiction packs.

## Running

```bash
cp .env.example .env   # then set POSTGRES_PASSWORD and OPENBURO_SECRET_KEY
docker compose up --build
```

Open <http://127.0.0.1:8000>: the first visit creates the first account, then sets up
two-factor login with an authenticator app (see
[docs/architecture.md](docs/architecture.md#login-and-permissions-m4)). The interface is in
Turkish, German and English. Until the HTTPS proxy for the office network is in place
(M4), keep it on this machine. The JSON API is documented at `/docs`.

The `worker` service reads the firm's mailbox (read-only, `OPENBURO_IMAP_*`) and runs
every incoming item through the pipeline. AI is off by default; see `.env.example` for a
local model (`docker compose --profile ollama up`) or an external provider, which needs
an explicit opt-in. Details: [docs/architecture.md](docs/architecture.md).

## Development

Requires [uv](https://docs.astral.sh/uv/) and a PostgreSQL 16 database for tests.

```bash
uv sync
export OPENBURO_TEST_DATABASE_URL=postgresql+psycopg://openburo:openburo@localhost:5432/openburo_test
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy core packs tests scripts
```

The test database is wiped on every run: use a dedicated one.
