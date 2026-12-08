# Writing a jurisdiction pack

A pack teaches the core about one jurisdiction: official channels, deadline rules,
holidays, document conventions and personal-data formats. The core contains no
country-specific logic, so everything a lawyer of that country would check lives in
the pack, in the country's language, citing the country's law.

This guide is for contributors who want to add a country (or a region, e.g. `de-by`).
The Türkiye pack (`packs/tr/`) is the complete example to read alongside it.

## Quick start

```bash
uv run python -m core.packs.scaffold xx --name "Exampleland" --country XX \
    --language xx --timezone Europe/Example --maintainer "Your Name"
uv run python -m core.packs.conformance          # "ok   xx"
```

This creates `packs/xx/`:
- `manifest.yaml`;
- `pack.py`, with every method of the interface and a TODO saying what to fill in;
- a `README.md` checklist.

The skeleton loads and passes the conformance check as it is. It deliberately contains
**no legal content**: no rules, holidays or patterns are guessed for you. Nothing is
overwritten if the directory exists.

## Step by step

Work in this order. Each step is useful on its own, and each step comes with tests that
use synthetic data only.

1. **Calendar.** Implement `holidays(year, region)`:
   - public holidays as `HolidayKind.PUBLIC`; half days as `HALF_DAY` (the afternoon
     before a holiday, if the law treats it so);
   - the court recess as one `COURT_RECESS` period;
   - regional holidays with `region` set (e.g. a German Land);
   - dates that move every year (religious holidays) in a data file, with the source and
     who checked it, like `packs/tr/data/religious_holidays.yaml`. A year without data
     returns what is known, and `compute_deadline` warns about the gap.

   Cite the law that sets each holiday in a comment.
2. **Deadline rules.** For each procedural period, add a `DeadlineRule`:
   - `id` (`<code>.<name>`, e.g. `zpo.berufung`), `title` in the country's language,
     `legal_basis` (the article), `trigger`, `length`, `unit` and `source_url`;
   - at least one `DeadlineExample` you computed by hand: an ordinary case, plus one that
     ends on a weekend or holiday and one that touches the court recess, if they apply.

   Leave `verified_by` empty: that is for the reviewing lawyer (below).
3. **Counting.** Implement `compute_deadline` with `core.deadlines.calc`:

   ```python
   calendar = HolidayCalendar(self.holidays(trigger.year) + self.holidays(trigger.year + 1))
   end = add_period(trigger, rule.length, rule.unit)
   steps = [f"Start: {trigger:%d.%m.%Y} …", f"{rule.legal_basis}: … → {end:%d.%m.%Y}"]
   due = roll(end, calendar.is_workday)    # only if the law moves a deadline off holidays
   ```

   - Write every step in `steps` and every assumption in `warnings`, in the pack's
     language.
   - **When the law leaves room, return the earlier date and say why.**
   - Honour `context.court_recess_exempt` and `context.region`.
4. **Recognising documents.** `classify_hints` finds file numbers, courts and document
   types with regular expressions and keyword lists, never a model. It also names the
   rules a document probably starts (`suggested_rule_ids`).

   `normalize_file_number` gives one canonical spelling, and must be idempotent. Only
   return file numbers you are sure about: they link items to matters automatically.
5. **Personal data.** `redaction_patterns` covers national ID numbers (with their check
   digit as `validate`) and local phone formats. The core already covers e-mail
   addresses, IBANs, international phone numbers and client names.
6. **Service date** (optional). `estimate_service_date` applies only if the channel
   tells you when a document was legally served. Example: Turkish e-Tebligat counts as
   served on the fifth day.
7. **Legislation server** (optional). `knowledge_servers` returns an MCP server for the
   country's legislation, its URL read from the environment (below).
8. **Review.** Run the conformance check and the tests, then ask a lawyer of the
   jurisdiction to verify the rules (below). Open a pull request with the pack's
   `README.md` checklist filled in.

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
| `knowledge_servers()` | `list[MCPServerConfig]`: legislation / case-law MCP servers the assistant may query (see "Legislation server" below) |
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

## Verification by a lawyer

The conformance check proves that a pack is consistent with itself. Only a lawyer of
the jurisdiction can say that it is right. A rule counts as verified when a lawyer has:
1. read the article at `source_url` (the version in force) and compared it with the
   rule's length, unit, trigger and counting;
2. recomputed every example by hand;
3. written their name in `verified_by` and the date in `verified_on`.

This happens in a pull request, so the review stays on record. The core shows
`rule_verified` on every computed deadline. The system status page shows how many of a
pack's rules are verified. Unverified rules work, but they are flagged everywhere.

When the law changes:
- update the rule and its examples;
- clear `verified_by` until the rule is checked again;
- raise the pack's `version`.

## Legislation server (knowledge)

`knowledge_servers()` may return MCP servers that the AI assistant uses to look up the
law when it answers questions ([assistant.md](assistant.md)). Rules:
- **Transport:** use `transport="http"` (Streamable HTTP).
- **Configuration:** read the URL, and any token, from environment variables named
  after the pack (`OPENBURO_<ID>_…`), so the firm decides which server it trusts.
- **Nothing configured:** return `[]`.
- **Headers:** put a token in `headers`. They are never logged or shown.
- **Read-only:** tools that declare `destructive_hint` are never offered to the model.

Example: the Türkiye pack reads `OPENBURO_TR_MEVZUAT_MCP_URL` and
`OPENBURO_TR_MEVZUAT_MCP_TOKEN`.

## Keeping a pack in its own repository

A pack does not have to live in this repository:
- **Install:** put its directory (named as its `id`) in a folder and point
  `OPENBURO_PACKS_DIR` there. With Docker Compose, mount that folder into the `api`
  and `worker` services.
- **Imports:** it is imported as `openburo_packs.<id>`, so relative imports work, but
  it must not import other packs.
- **CI:** run `uv run python -m core.packs.conformance <packs_dir>` against the OpenBüro
  version you target.

## Versions and licences

- **`version`** is the pack's own version. Raise it on every change to rules or
  holidays.
- **`interface_version`** is the version of `JurisdictionPack` the pack was written for
  (now `1`). A core that is older than the pack refuses to load it with a clear message.
  New optional interface features are added without raising it.
- **Licence:** the core is AGPL-3.0. A pack may choose its own licence (e.g.
  Apache-2.0) in `license`; packs contributed to this repository default to
  AGPL-3.0-only.

## Before you open the pull request

- [ ] `uv run python -m core.packs.conformance` passes.
- [ ] Every rule has `legal_basis`, `source_url` and examples, including edge cases.
- [ ] Holidays and the recess cite the law that sets them; moving dates are in a data
      file with their source.
- [ ] Steps and warnings explain the computation in the pack's language.
- [ ] Tests for the pack (deadlines, holidays, hints, redaction), with synthetic data
      only: no real names, ID numbers, file numbers or documents.
- [ ] `ruff` and `mypy --strict` pass on the pack.
- [ ] The pack's README lists what is verified and what is not.
