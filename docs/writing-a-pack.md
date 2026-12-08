# Writing a jurisdiction pack

A pack teaches the core about one jurisdiction: official channels, deadline rules,
holidays and document conventions. The core itself contains no country-specific logic.

> The interface is at version 0 and may still change. A full guide follows in M7.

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
interface_version: 1       # the JurisdictionPack interface this pack was written for
timezone: Europe/Istanbul  # IANA time zone of the courts
```

Unknown keys are rejected, so typos fail loudly. A pack written for a newer interface
than the core supports is refused at startup with a clear message.

## The interface

`core/packs/interface.py` defines `JurisdictionPack` and its data types:

| Method | Returns |
|---|---|
| `sources()` | `list[Source]`: official channels that deliver documents |
| `deadline_rules()` | `list[DeadlineRule]`: how procedural deadlines are computed |
| `holidays(year, region=None)` | `list[Holiday]`: days or periods (e.g. court recess) |
| `classify_hints(item)` | `ClassificationHints`: document type, court, file numbers |
| `knowledge_servers()` | `list[MCPServerConfig]`: legislation / case-law MCP servers the assistant may query. Use `transport="http"` and read the URL and any token from the environment; return `[]` when nothing is configured (see [assistant.md](assistant.md)). |
| `redaction_patterns()` | `list[RedactionPattern]`: local personal data to pseudonymize before AI calls |
| `compute_deadline(rule_id, trigger_date, context)` | `DeadlineComputation`: due date, steps, warnings |
| `estimate_service_date(item)` | `ServiceDateEstimate` or `None`: when an inbound item was legally served |
| `normalize_file_number(value)` | canonical form of an official file number (must be idempotent) |

### classify_hints

Runs on every inbound item, before any AI call, on the subject, body and the text of
attachments. Keep it deterministic (regular expressions, keyword lists): its result is
shown to the model as a hint and drives automatic linking.

- `file_numbers` are keyed like `Matter.file_numbers` (e.g. `{"esas": "2026/123"}`).
  A number found here that matches exactly one open matter links the item to it
  automatically, so only return numbers you are sure about.
- Facts about official senders (e.g. the address an e-Tebligat notification comes
  from) belong here only once verified against a real notification, never guessed.

### redaction_patterns

The core pseudonymizes e-mail addresses, IBANs (mod-97 checked), international phone
numbers and the firm's client names. A pack adds what is local, e.g. national ID numbers
with their check digits and national phone formats:

```python
RedactionPattern("TCKN", re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)"), validate=tckn_is_valid)
```

`kind` becomes the placeholder (`[TCKN_1]`); `validate` rejects false positives.

The entrypoint may be a class (instantiated with no arguments) or an object. It must have
an `id` attribute equal to the manifest id.

### compute_deadline

Raise `KeyError` for an unknown rule id. Use `core.deadlines.calc` for the arithmetic
(`add_period`, `HolidayCalendar`) and keep the country's counting rules in the pack.

- Explain every step in `steps`, citing the article, so a lawyer can check the date.
- Put every assumption and open legal question in `warnings`.
- **When in doubt, return the earlier date and warn.** Never pick the later reading.
- Honour `context.court_recess_exempt`.
- Cite each rule's article in `DeadlineRule.legal_basis`, checked against the official text.

### estimate_service_date

Return `None` unless you can tell from the channel how the document was served. Write the
explanation as a warning: it is shown first on the proposed deadline, and the lawyer must
verify the date before approving.

### Deadline rules: sources, verification and examples

Each `DeadlineRule` carries:

| Field | Meaning |
|---|---|
| `legal_basis` | the article that sets the period, e.g. `HMK m. 345` |
| `source_url` | where its official text can be read |
| `examples` | at least one hand-computed case: trigger, expected due date and context |
| `verified_by`, `verified_on` | the lawyer of the jurisdiction who checked the rule and its examples against the source, and when; empty until someone has |
| `direction` | `after` (the default) or `before` (e.g. "at the latest two weeks before the hearing") |
| `counting` | `calendar` (the default) or `business` days |

The core reports `rule_verified` on every computation. `core.deadlines.calc` has
helpers for both directions and both kinds of counting (`subtract_period`,
`add_business_days`, `roll`, `HolidayCalendar.is_workday`).

### Several jurisdictions in one firm

A firm can load several packs. Each pack only ever has to know its own country:
- **File numbers** found by a pack are compared only with matters of that pack (or of no
  stated pack), using that pack's `normalize_file_number`.
- **Deadline proposals:** for an item linked to a matter, only the matter's pack proposes
  deadlines. If several packs claim an unlinked notice, none proposes anything. The
  conflict is recorded in `extracted.jurisdiction_conflict` for the lawyer to resolve.
- **Region:** a matter's `region` (e.g. a German Land) is passed to the pack as
  `DeadlineContext.region`, so regional holidays can apply.

## Conformance

Every pack must pass `core.packs.conformance`:
- rule ids are unique;
- every rule cites an article and has examples;
- every example recomputes to its expected date and comes with explanation steps;
- an unknown rule raises `KeyError`;
- holidays are well-formed;
- file number normalization is idempotent.

The repository runs the check in its test suite. A pack kept elsewhere should run
`uv run python -m core.packs.conformance <packs_dir>` in its CI.

The check tests form and consistency, not legal correctness. Legal correctness is what the
rule's `verified_by` lawyer is for.

## Loading

At startup the API loads every pack in `OPENBURO_PACKS_DIR` (default `./packs`), or only
those listed in `OPENBURO_ENABLED_PACKS`. A broken pack stops startup: running with
silently missing deadline rules would be worse. `GET /packs` lists the loaded packs.

## Tests

Use synthetic data only, never real client documents. See `tests/test_packs.py`.
