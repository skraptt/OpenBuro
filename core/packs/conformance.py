"""Checks every jurisdiction pack must pass, whoever wrote it.

    uv run python -m core.packs.conformance [packs_dir]

Exits non-zero and lists the problems if a pack fails. The repository's own packs run
these checks in the test suite (tests/test_pack_conformance.py); a pack kept in another
repository should run this command in its CI.

The checks are about form and self-consistency (citations, examples, explanations), not
about legal correctness: that is what the rule's ``verified_by`` lawyer is for.
"""

import sys
from datetime import date
from pathlib import Path

from core.config import REPO_ROOT
from core.packs.interface import DeadlineContext, HolidayKind
from core.packs.loader import LoadedPack, PackLoadError, discover

SAMPLE_FILE_NUMBERS = ["2026/123", " 2026 / 0123 ", "2 O 123/26", "ABC-1"]


def check_pack(loaded: LoadedPack, *, year: int | None = None) -> list[str]:
    """Problems found in one pack; an empty list means it conforms."""
    pack, pack_id = loaded.pack, loaded.manifest.id
    problems: list[str] = []
    rules = pack.deadline_rules()
    ids = [r.id for r in rules]
    if len(ids) != len(set(ids)):
        problems.append("deadline rule ids are not unique")

    for rule in rules:
        where = f"rule {rule.id}"
        if not rule.legal_basis.strip():
            problems.append(f"{where}: no legal_basis (cite the article)")
        if not rule.examples:
            problems.append(f"{where}: no hand-computed example")
        for example in rule.examples:
            context = DeadlineContext(
                court_recess_exempt=example.court_recess_exempt, region=example.region
            )
            try:
                result = pack.compute_deadline(rule.id, example.trigger, context)
            except Exception as exc:
                problems.append(f"{where}: compute failed for {example.trigger}: {exc!r}")
                continue
            if result.due_date != example.due:
                problems.append(
                    f"{where}: example {example.trigger} expects {example.due},"
                    f" got {result.due_date}"
                )
            if (result.pack_id, result.rule_id) != (pack_id, rule.id):
                problems.append(f"{where}: computation names {result.pack_id}/{result.rule_id}")
            if not result.steps:
                problems.append(f"{where}: computation has no explanation steps")
            if result.trigger_date != example.trigger:
                problems.append(f"{where}: computation changed the trigger date")
            if rule.direction == "after" and result.due_date < example.trigger:
                problems.append(f"{where}: due date before the trigger")
            if rule.direction == "before" and result.due_date > example.trigger:
                problems.append(f"{where}: due date after the trigger")

    try:
        pack.compute_deadline("__no_such_rule__", date(2026, 1, 1), DeadlineContext())
    except KeyError:
        pass
    except Exception as exc:
        problems.append(f"an unknown rule must raise KeyError, not {exc!r}")
    else:
        problems.append("an unknown rule must raise KeyError")

    for holiday in pack.holidays(year or date.today().year):
        if holiday.end < holiday.start:
            problems.append(f"holiday {holiday.name}: ends before it starts")
        if holiday.kind is HolidayKind.HALF_DAY and holiday.end != holiday.start:
            problems.append(f"holiday {holiday.name}: a half day must be a single day")

    for value in SAMPLE_FILE_NUMBERS:
        once = pack.normalize_file_number(value)
        if pack.normalize_file_number(once) != once:
            problems.append(f"normalize_file_number is not idempotent for {value!r}")
    return problems


def main(argv: list[str]) -> int:
    packs_dir = Path(argv[1]) if len(argv) > 1 else REPO_ROOT / "packs"
    try:
        packs = discover(packs_dir)
    except PackLoadError as exc:
        print(f"FAIL: {exc}")
        return 1
    failed = False
    for pack_id, loaded in sorted(packs.items()):
        problems = check_pack(loaded)
        print(f"{'ok  ' if not problems else 'FAIL'} {pack_id}")
        for problem in problems:
            print(f"     - {problem}")
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
