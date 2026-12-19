# AI assistant

The assistant reads a matter and helps the lawyer. It drafts and explains; it never
decides, files or sends anything. It is off until the firm sets up a model
(`OPENBURO_AI_*` in `.env`, see [architecture.md](architecture.md#ai-and-confidentiality)).

| Where | What |
|---|---|
| Matter page → **AI summary** | overview, facts with their sources, parties, stage, open points, next steps |
| Matter page → **Ask about this matter** | answers about the matter; the law is looked up on a legislation server if one is connected |
| Item page → **Reply draft** | a reply to edit, copy or download as `.eml`. OpenBüro never sends it. |

## What leaves the server

| To | What | What not |
|---|---|---|
| The model, if external (only with `OPENBURO_AI_ALLOW_EXTERNAL=true`) | matter records and items, **redacted**: client names, ID numbers, IBANs, phone numbers and e-mail addresses become `[NAME_1]`, `[TCKN_1]`, ... | the real values |
| A legislation server | the tool calls the model writes, e.g. `{"query": "istinaf süresi"}`, with placeholders | documents, items, names |

Every model call and every legislation lookup is in the audit log, with the model and
the requesting user. The audit log has counts, not content. The search terms are kept
with the stored question, so a lawyer can see what was looked up.

## Connecting Türk Mevzuat MCP

The Türkiye pack offers a Türk Mevzuat MCP server to the assistant when its address is
set. The firm chooses the server: one it runs itself, or one it trusts.

```bash
# .env
OPENBURO_TR_MEVZUAT_MCP_URL=https://mevzuat.example/mcp   # Streamable HTTP endpoint
OPENBURO_TR_MEVZUAT_MCP_TOKEN=                             # optional: sent as a Bearer token
```

- **Connection:** the assistant connects for each question, lists the server's tools
  and offers them to the model. It skips any tool that declares itself destructive.
- **Limits:** the model may call tools for at most 6 turns; each result is capped at
  20,000 characters and is treated as data, not instructions.
- **Unreachable server:** the page says so and nothing is stored. Without a server, the
  assistant says that it cannot look up the law.
- **Answers:** they cite the article (e.g. "HMK m. 345") and the link from the tool
  result. The model is told never to quote the law from memory, never to compute a
  deadline (deadlines come from the deadline engine) and to say what is uncertain.

Other packs add their own servers through `JurisdictionPack.knowledge_servers()`
(see [writing-a-pack.md](writing-a-pack.md)): an `MCPServerConfig` with
`transport="http"`, a URL and optional headers, read from the environment.

## The firm's data for your own AI assistant (MCP)

OpenBüro can also be the **server**: a lawyer's own MCP client, such as Claude Desktop,
Claude Code or another assistant, then works with the firm's matters, items and
deadlines. Because such clients usually send what they read to an external model,
this is **off until the firm switches it on**:

```bash
# .env
OPENBURO_MCP_ENABLED=true
OPENBURO_MCP_REDACT=true      # default: personal data becomes [NAME_1], [TCKN_1], ...
OPENBURO_MCP_TOKEN_MAX_DAYS=365
```

**Endpoint:** `https://<OPENBURO_SITE_ADDRESS>/mcp` (Streamable HTTP, behind the HTTPS
proxy). Every request needs a **personal token**:
- **Creating one:** *My account → MCP access tokens* (click your name in the top bar).
- **Storage:** the token is shown once; only its SHA-256 is stored.
- **Expiry:** after 30, 90 or 365 days, or when revoked. A token of a deactivated user
  stops working at once.
- **Requests without a valid token** get a 401 before the MCP layer sees them.

The page shows a configuration snippet to paste into the client, for example:

```json
{
  "mcpServers": {
    "openburo": {
      "type": "http",
      "url": "https://openburo.internal/mcp",
      "headers": { "Authorization": "Bearer obk_…" }
    }
  }
}
```

The computer must trust the office certificate ([https.md](https.md)).

| Tool | Scope | What it does |
|---|---|---|
| `search_matters` | read | by title, office reference, client, file number |
| `get_matter` | read | a matter with its open deadlines, tasks, recent items, AI summary |
| `list_inbox` | read | incoming items with their triage summary |
| `get_item` | read | one item's text and attachment text |
| `upcoming_deadlines` | read | overdue and upcoming deadlines |
| `propose_task` | propose | a task **proposal** |
| `propose_deadline` | propose | a deadline computed by the deadline engine from a pack rule, as a **proposal** |

**Proposals only:** no tool approves, sends, edits or deletes. Proposals wait in
*Approvals*, and deadlines still need a lawyer.

**Redaction:** what the server returns is redacted. Placeholders that the client
sends back, e.g. in a task title, are restored with the mapping kept in memory for
that token (12 hours).

**Audit:** every tool call, reads included, is in the audit log as `mcp.<tool>`. The
actor is the AI, the user is the token's owner and the model is `mcp:<token name>`.
The detail holds ids and counts, never content.
