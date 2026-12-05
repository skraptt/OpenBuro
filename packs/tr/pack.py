"""Türkiye pack, v0: a stub that satisfies the pack interface.

Planned content (see CLAUDE.md §7):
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
    Source,
)


class TurkeyPack:
    id = "tr"

    def sources(self) -> list[Source]:
        return []

    def deadline_rules(self) -> list[DeadlineRule]:
        return []

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]:
        return []

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints:
        return ClassificationHints()

    def knowledge_servers(self) -> list[MCPServerConfig]:
        return []
