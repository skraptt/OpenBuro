import re
import string
from pathlib import Path

import pytest

from core.inbound.models import Channel, Classification, InboundStatus, LinkMethod
from core.proposals import ProposalStatus
from core.users.models import UserRole
from core.web import pages_inbox
from core.web.context import TEMPLATES_DIR
from core.web.i18n import LANGUAGES, Formatter, catalog, negotiate, translate

KEY = re.compile(r"""_\('([a-z0-9_.]+)'""")
DYNAMIC = {
    "status.": [s.value for s in InboundStatus],
    "class.": [c.value for c in Classification],
    "channel.": [c.value for c in Channel],
    "link.": [m.value for m in LinkMethod],
    "proposal.": [p.value for p in ProposalStatus],
    "role.": [r.value for r in UserRole],
    "inbox.tab.": list(pages_inbox.TABS),
    "done.": ["linked", "unlinked", "queued", "archived", "restored"],
}
PYTHON_KEYS = {
    "auth.error.generic",
    "auth.error.locked",
    "auth.error.rate_limited",
    "auth.error.wrong_code",
    "auth.error.weak_password",
    "auth.error.wrong_password",
    "error.not_found",
    "error.conflict",
    "error.forbidden",
    "error.invalid",
}


def _used_keys() -> set[str]:
    keys = set(PYTHON_KEYS)
    for template in Path(TEMPLATES_DIR).rglob("*.html"):
        for key in KEY.findall(template.read_text("utf-8")):
            if key.endswith("."):
                assert key in DYNAMIC, f"{template.name}: dynamic key {key} not listed"
                keys |= {key + suffix for suffix in DYNAMIC[key]}
            else:
                keys.add(key)
    return keys


@pytest.mark.parametrize("lang", list(LANGUAGES))
def test_every_used_key_is_translated(lang: str) -> None:
    missing = sorted(k for k in _used_keys() if not catalog(lang).get(k))
    assert missing == []


def test_catalogs_have_the_same_keys_and_placeholders() -> None:
    def fields(text: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}

    reference = catalog("en")
    for lang in LANGUAGES:
        assert set(catalog(lang)) == set(reference), lang
        for key, text in catalog(lang).items():
            assert fields(text) == fields(reference[key]), (lang, key)


def test_translate_and_negotiate() -> None:
    assert translate("de", "inbox.proposed_deadlines", n=2).startswith("2 ")
    assert translate("tr", "no.such.key") == "no.such.key"
    assert negotiate("fr-FR,de;q=0.8,en;q=0.5", "tr") == "de"
    assert negotiate("fr", "tr") == "tr"
    assert negotiate(None, "en") == "en"


def test_dates() -> None:
    from datetime import UTC, date, datetime

    assert Formatter("tr", "Europe/Istanbul").date(date(2026, 12, 7), weekday=True) == (
        "Pzt 07.12.2026"
    )
    assert Formatter("en", "Europe/Berlin").date(date(2026, 12, 7)) == "7 Dec 2026"
    late = datetime(2026, 12, 7, 22, 30, tzinfo=UTC)
    assert Formatter("de", "Europe/Istanbul").datetime(late) == "08.12.2026 01:30"
