"""Measure the configured AI provider on the labelled synthetic set.

    uv run python -m scripts.eval_classify [--labels eval/classify_labels.yaml] [--yes]

This sends every message to the provider configured in the environment
(OPENBURO_AI_PROVIDER, OPENBURO_AI_MODEL, ...). With an external provider that
costs money: the script shows what it will do and asks before sending anything.
Never run it in CI. It uses no database and stores no files.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

import yaml

from core.ai.base import AIError, AIRefusedError
from core.ai.classify import ItemForAI, classify_item
from core.ai.factory import build_provider
from core.ai.redact import Redactor
from core.channels.email.parse import parse_email
from core.config import REPO_ROOT, get_settings
from core.inbound.extract import TextStatus, extract_text
from core.inbound.linking import generic_file_number
from core.packs.loader import discover


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--labels", type=Path, default=REPO_ROOT / "eval/classify_labels.yaml")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args()

    settings = get_settings()
    provider = build_provider(settings)
    if provider is None:
        print("AI is off (OPENBURO_AI_PROVIDER=none): nothing to measure.")
        return 1
    cases = yaml.safe_load(args.labels.read_text(encoding="utf-8"))
    where = "an EXTERNAL service (billed)" if provider.external else "a local model"
    print(f"{len(cases)} messages → {provider.name}:{provider.model} ({where})")
    if not args.yes and input("Send them? [y/N] ").strip().lower() != "y":
        print("Cancelled.")
        return 1

    packs = discover(settings.packs_dir, settings.enabled_pack_ids())
    patterns = [p for lp in packs.values() for p in lp.pack.redaction_patterns()]
    normalize = (
        next(iter(packs.values())).pack.normalize_file_number
        if len(packs) == 1
        else generic_file_number
    )
    confusion: Counter[tuple[str, str]] = Counter()
    numbers_ok = tokens_in = tokens_out = 0
    for case in cases:
        parsed = parse_email((REPO_ROOT / case["file"]).read_bytes())
        texts = [extract_text(a.data, a.content_type, a.filename) for a in parsed.attachments]
        item = ItemForAI(
            sender=parsed.sender,
            subject=parsed.subject,
            received_at=parsed.date.isoformat() if parsed.date else "",
            body_text=parsed.body_text,
            attachment_text="\n".join(t.text for t in texts if t.status is TextStatus.EXTRACTED),
            attachment_names=[a.filename or "" for a in parsed.attachments],
        )
        redactor = Redactor(patterns=patterns) if settings.ai_redact else None
        try:
            outcome = classify_item(provider, item, {}, redactor=redactor)
        except AIRefusedError:
            confusion[(case["category"], "REFUSED")] += 1
            continue
        except AIError as exc:
            print(f"{case['file']}: {exc}", file=sys.stderr)
            confusion[(case["category"], "ERROR")] += 1
            continue
        got = outcome.output.category.value
        confusion[(case["category"], got)] += 1
        expected_numbers = {normalize(n) for n in case["file_numbers"]}
        found = {normalize(n) for n in outcome.output.file_numbers}
        numbers_ok += expected_numbers <= found
        tokens_in += outcome.result.input_tokens or 0
        tokens_out += outcome.result.output_tokens or 0
        mark = "ok " if got == case["category"] else "XX "
        print(f"{mark} {case['file']}: expected {case['category']}, got {got}")

    correct = sum(n for (want, got), n in confusion.items() if want == got)
    print(f"\ncategory accuracy: {correct}/{len(cases)}")
    print(f"file numbers found: {numbers_ok}/{len(cases)}")
    print(f"tokens: {tokens_in} in, {tokens_out} out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
