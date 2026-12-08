# Deadline MCP server

`core/deadline_mcp/` is a standalone [MCP](https://modelcontextprotocol.io) server. It lets
any MCP client, for example an AI assistant on a lawyer's laptop, compute procedural
deadlines and read court calendars from the installed jurisdiction packs.

**It touches no client data.** It needs no database, no login and no `OPENBURO_SECRET_KEY`;
it only reads `packs/`. Questions such as "service on 10 July, HMK appeal: last day?"
contain no personal data, so this server is safe to use from any assistant, including a
cloud one. (A server for the firm's own data, inbox, matters and deadlines, is a separate
piece of work for M5. It needs per-user tokens, the AI opt-in and redaction rules, and
the audit log.)

## Tools

All tools are read-only.

| Tool | What it returns |
|---|---|
| `list_packs` | installed jurisdictions: id, country, languages, time zone, number of rules |
| `list_deadline_rules(pack_id, query?)` | rules with legal basis, length, counting, and whether a lawyer verified them |
| `compute_deadline(pack_id, rule_id, trigger_date, court_recess_exempt?, region?)` | due date, the counting steps, warnings, `rule_verified`, and a notice |
| `list_holidays(pack_id, year, region?)` | public holidays, half days and the court recess |

What the answers contain:
- They are the same as the web interface and the API (`core.deadlines.service.compute_with`):
  - where the law leaves room, the earlier date, with a warning;
  - steps and warnings in the pack's language, because they quote the law.
- Every answer carries a notice that it is a proposal for a lawyer to verify, not legal advice.
- The server instructions ask the client to show the steps, the warnings and the notice
  together with the date.

## Running

```bash
uv run python -m core.deadline_mcp                      # stdio, for desktop clients
uv run python -m core.deadline_mcp --http --port 8765   # Streamable HTTP at /mcp
```

HTTP mode:
- It binds to `127.0.0.1` by default.
- It refuses requests whose `Host` header is not local (DNS-rebinding protection).
- There is no authentication: put it behind the office proxy before you use `--host 0.0.0.0`.

`OPENBURO_PACKS_DIR` and `OPENBURO_ENABLED_PACKS` choose the packs, as for the API.

### Claude Desktop (or another client with a JSON config)

```json
{
  "mcpServers": {
    "openburo-deadlines": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/openburo", "python", "-m", "core.deadline_mcp"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add openburo-deadlines -- uv run --directory /path/to/openburo python -m core.deadline_mcp
```

## Tests

`tests/test_deadline_mcp.py` calls every tool in-process and runs the module once as a
real stdio subprocess, with an unreachable database URL to show that it needs no database.
