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
