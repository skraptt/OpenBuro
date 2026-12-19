"""Create the skeleton of a new jurisdiction pack (docs/writing-a-pack.md).

    uv run python -m core.packs.scaffold <id> --name "Exampleland" --country XX \\
        --language xx --timezone Europe/Example [--maintainer "…"] [--packs-dir packs]

The skeleton loads and passes the conformance check as it is, with no rules, holidays
or hints yet. It contains no legal content: every place to fill in is marked TODO and
says which source to cite. Nothing is overwritten.
"""

import argparse
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.config import REPO_ROOT
from core.packs.manifest import PACK_ID_PATTERN

MANIFEST = """\
id: {id}
name: {name}
country: {country}
languages: [{language}]
version: 0.1.0
maintainer: {maintainer}
license: {license}
entrypoint: pack:{cls}
interface_version: 1
timezone: {timezone}
"""

INIT = '"""{name} jurisdiction pack for OpenBüro."""\n'

PACK = '''\
"""{name} ({country}): the jurisdiction pack.

Fill in, in this order (docs/writing-a-pack.md, "Step by step"):
1. calendar: public holidays and any court recess, with the law that sets them;
2. deadline rules: one DeadlineRule per period, citing the article, with examples;
3. counting: how {name} counts periods (start day, end on a holiday, recess);
4. classify hints and redaction patterns: file numbers, courts, national ID numbers;
5. knowledge servers: a legislation MCP server, if there is one.

Every legal statement must come from the official text and name it. When the law
leaves room, return the EARLIER date with a warning.
"""

from datetime import date

from core.inbound.schemas import InboundItemRead
from core.packs.interface import (
    ClassificationHints,
    DeadlineComputation,
    DeadlineContext,
    DeadlineRule,
    Holiday,
    MCPServerConfig,
    RedactionPattern,
    ServiceDateEstimate,
    Source,
)

PACK_ID = "{id}"

# TODO: one DeadlineRule per procedural period: id, title, legal_basis (the article),
# trigger, length, unit, source_url and at least one hand-computed example. Leave
# verified_by empty until a lawyer of {name} has checked the rule against the source.
RULES: list[DeadlineRule] = []


class {cls}:
    id = PACK_ID

    def sources(self) -> list[Source]:
        # TODO: official channels that deliver documents (e.g. an e-delivery mailbox).
        return []

    def deadline_rules(self) -> list[DeadlineRule]:
        return list(RULES)

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]:
        # TODO: public holidays (with `region` for regional ones) and the court recess,
        # each from the law that sets it. Return [] for a year you have no data for.
        return []

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints:
        # TODO: deterministic patterns only: file number formats, court names, document
        # types. Return only file numbers you are sure about: they link items to matters.
        return ClassificationHints()

    def knowledge_servers(self) -> list[MCPServerConfig]:
        # TODO (optional): a legislation MCP server, its URL read from the environment.
        return []

    def redaction_patterns(self) -> list[RedactionPattern]:
        # TODO: national ID numbers (with their check digits), local phone formats.
        return []

    def compute_deadline(
        self, rule_id: str, trigger_date: date, context: DeadlineContext
    ) -> DeadlineComputation:
        rule = next((r for r in RULES if r.id == rule_id), None)
        if rule is None:
            raise KeyError(rule_id)
        # TODO: count the period the way {name}'s procedural law does, with
        # core.deadlines.calc (add_period, HolidayCalendar, roll), explaining every step
        # in `steps` and every assumption in `warnings`.
        raise NotImplementedError("the counting rules of {name} are not written yet")

    def estimate_service_date(self, item: InboundItemRead) -> ServiceDateEstimate | None:
        # TODO (optional): only if the channel tells when a document was legally served.
        return None

    def normalize_file_number(self, value: str) -> str:
        # TODO: the canonical form of an official file number. Must be idempotent.
        return " ".join(value.split())
'''

README = """\
# {name} ({id})

OpenBüro jurisdiction pack. Status: **skeleton**: no rules yet.

Before this pack is used in a firm:
- [ ] holidays and the court recess, from the law that sets them (cite it);
- [ ] deadline rules with `legal_basis`, `source_url` and hand-computed examples;
- [ ] counting rules explained step by step; the earlier date with a warning where
      the law leaves room;
- [ ] each rule checked by a lawyer of {name} (`verified_by`, `verified_on`);
- [ ] tests with synthetic documents only;
- [ ] `uv run python -m core.packs.conformance` passes.

See docs/writing-a-pack.md.
"""


def class_name(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    base = "".join(w[:1].upper() + w[1:] for w in words) or "New"
    if base[0].isdigit():
        base = "Pack" + base
    return f"{base}Pack"


def create(
    packs_dir: Path,
    pack_id: str,
    *,
    name: str,
    country: str,
    language: str,
    timezone: str,
    maintainer: str = "OpenBüro contributors",
    license_id: str = "AGPL-3.0-only",
) -> Path:
    """Write the skeleton; returns its directory. Raises ValueError on bad input."""
    if not re.fullmatch(PACK_ID_PATTERN, pack_id):
        raise ValueError(f"pack id {pack_id!r}: lowercase ISO code, e.g. 'de' or 'de-by'")
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise ValueError(f"country {country!r}: ISO 3166-1 alpha-2, e.g. 'DE'")
    if not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]+)*", language):
        raise ValueError(f"language {language!r}: a BCP 47 tag, e.g. 'de'")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown time zone {timezone!r}") from exc
    for text in (name, maintainer, license_id):
        if "\n" in text or not text.strip():
            raise ValueError("name, maintainer and license must be one non-empty line")
    target = packs_dir / pack_id
    if target.exists():
        raise ValueError(f"{target} already exists: nothing was written")

    values = {
        "id": pack_id,
        "name": name.strip(),
        "country": country,
        "language": language,
        "timezone": timezone,
        "maintainer": maintainer.strip(),
        "license": license_id.strip(),
        "cls": class_name(name),
    }
    target.mkdir(parents=True)
    (target / "manifest.yaml").write_text(MANIFEST.format(**values), "utf-8")
    (target / "__init__.py").write_text(INIT.format(**values), "utf-8")
    (target / "pack.py").write_text(PACK.format(**values), "utf-8")
    (target / "README.md").write_text(README.format(**values), "utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.packs.scaffold", description=__doc__)
    parser.add_argument("id")
    parser.add_argument("--name", required=True)
    parser.add_argument("--country", required=True)
    parser.add_argument("--language", required=True)
    parser.add_argument("--timezone", required=True)
    parser.add_argument("--maintainer", default="OpenBüro contributors")
    parser.add_argument("--license", default="AGPL-3.0-only", dest="license_id")
    parser.add_argument("--packs-dir", type=Path, default=REPO_ROOT / "packs")
    args = parser.parse_args(argv)
    try:
        target = create(
            args.packs_dir,
            args.id,
            name=args.name,
            country=args.country,
            language=args.language,
            timezone=args.timezone,
            maintainer=args.maintainer,
            license_id=args.license_id,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"created {target}")
    print(f"next: uv run python -m core.packs.conformance {args.packs_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
