"""Türkiye pack.

- M2: classification hints (esas / karar / icra dosya numbers, court names,
  document types) and redaction patterns (T.C. Kimlik No, Turkish phone numbers).
- M3: holidays incl. arife half days and adli tatil, HMK / İİK / CMK / İYUK deadline
  rules with step-by-step explanations, e-tebligat service date estimate.
- M5: knowledge server: a Türk Mevzuat MCP server at OPENBURO_TR_MEVZUAT_MCP_URL.

Planned (see CLAUDE.md §7):
- Sources: e-Tebligat / KEP mailbox first. No UYAP access until the legal
  question in CLAUDE.md §7 is settled.
"""

import os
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

from . import calendar, deadlines
from .classify import classify_text, normalize_file_number
from .redaction import PATTERNS

# The Türk Mevzuat MCP server the assistant may query (legislation texts). Empty: off.
MEVZUAT_URL_ENV = "OPENBURO_TR_MEVZUAT_MCP_URL"
MEVZUAT_TOKEN_ENV = "OPENBURO_TR_MEVZUAT_MCP_TOKEN"


class TurkeyPack:
    id = "tr"

    def sources(self) -> list[Source]:
        return []

    def deadline_rules(self) -> list[DeadlineRule]:
        return list(deadlines.RULES)

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]:
        return calendar.holidays(year)

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints:
        text = "\n".join(
            part for part in (item.subject, item.body_text, item.attachment_text) if part
        )
        hints = classify_text(text)
        if hints.is_official_notice:
            hints.suggested_rule_ids = deadlines.suggested_rules(hints.document_type, hints.court)
        return hints

    def knowledge_servers(self) -> list[MCPServerConfig]:
        """Türk Mevzuat MCP, if the firm configured its address (docs/assistant.md)."""
        url = os.environ.get(MEVZUAT_URL_ENV, "").strip()
        if not url:
            return []
        token = os.environ.get(MEVZUAT_TOKEN_ENV, "").strip()
        return [
            MCPServerConfig(
                name="tr-mevzuat",
                title="Türk Mevzuat",
                transport="http",
                url=url,
                headers={"Authorization": f"Bearer {token}"} if token else {},
            )
        ]

    def redaction_patterns(self) -> list[RedactionPattern]:
        return list(PATTERNS)

    def compute_deadline(
        self, rule_id: str, trigger_date: date, context: DeadlineContext
    ) -> DeadlineComputation:
        return deadlines.compute(rule_id, trigger_date, context)

    def estimate_service_date(self, item: InboundItemRead) -> ServiceDateEstimate | None:
        return deadlines.estimate_service_date(item)

    def normalize_file_number(self, value: str) -> str:
        return normalize_file_number(value)
