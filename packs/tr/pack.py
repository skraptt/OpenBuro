"""Türkiye pack.

v1 (M2): classification hints (esas / karar / icra dosya numbers, court names,
document types) and redaction patterns (T.C. Kimlik No, Turkish phone numbers).

Planned (see CLAUDE.md §7):
- M3: resmi tatiller incl. arife half-days, adli tatil (20 Temmuz – 31 Ağustos),
  common HMK / İİK / CMK / İYUK deadline rules.
- Sources: e-Tebligat / KEP mailbox first. No UYAP access until the legal
  question in CLAUDE.md §7 is settled.
- Knowledge: Türk Mevzuat MCP.
"""

from core.inbound.schemas import InboundItemRead
from core.packs.interface import (
    ClassificationHints,
    DeadlineRule,
    Holiday,
    MCPServerConfig,
    RedactionPattern,
    Source,
)

from .classify import classify_text
from .redaction import PATTERNS


class TurkeyPack:
    id = "tr"

    def sources(self) -> list[Source]:
        return []

    def deadline_rules(self) -> list[DeadlineRule]:
        return []

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]:
        return []

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints:
        text = "\n".join(
            part for part in (item.subject, item.body_text, item.attachment_text) if part
        )
        return classify_text(text)

    def knowledge_servers(self) -> list[MCPServerConfig]:
        return []

    def redaction_patterns(self) -> list[RedactionPattern]:
        return list(PATTERNS)
