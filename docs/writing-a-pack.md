# Writing a jurisdiction pack

A pack teaches the core about one jurisdiction: official channels, deadline rules,
holidays and document conventions. The core itself contains no country-specific logic.

> The interface is at version 0. It will change as the deadline engine (M3) and the
> inbound pipeline (M2) are built. A full guide follows in M7.

## Layout

```
packs/<id>/
├── manifest.yaml
├── __init__.py
└── pack.py        # or any module named by the entrypoint
```

The directory name must equal the manifest `id`. The pack is imported as the package
`openburo_packs.<id>`, so relative imports inside the pack work.

## manifest.yaml

```yaml
id: tr                     # lowercase ISO country code, optionally with a suffix: de-by
name: Türkiye
country: TR                # ISO 3166-1 alpha-2
languages: [tr]
version: 0.1.0
maintainer: OpenBüro contributors
license: AGPL-3.0-only     # optional
entrypoint: pack:TurkeyPack  # <module>:<class or object>
```

Unknown keys are rejected, so typos fail loudly.

## The interface

`core/packs/interface.py` defines `JurisdictionPack` and its data types:

| Method | Returns |
|---|---|
| `sources()` | `list[Source]`: official channels that deliver documents |
| `deadline_rules()` | `list[DeadlineRule]`: how procedural deadlines are computed |
| `holidays(year, region=None)` | `list[Holiday]`: days or periods (e.g. court recess) |
| `classify_hints(item)` | `ClassificationHints`: document type, court, file numbers |
| `knowledge_servers()` | `list[MCPServerConfig]`: legislation / case-law MCP servers |

The entrypoint may be a class (instantiated with no arguments) or an object. It must have
an `id` attribute equal to the manifest id.

## Loading

At startup the API loads every pack in `OPENBURO_PACKS_DIR` (default `./packs`), or only
those listed in `OPENBURO_ENABLED_PACKS`. A broken pack stops startup: running with
silently missing deadline rules would be worse. `GET /packs` lists the loaded packs.

## Tests

Use synthetic data only, never real client documents. See `tests/test_packs.py`.
