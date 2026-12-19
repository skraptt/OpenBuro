"""Deutschland pack (v0, draft).

- Calendar: nationwide and Land holidays (computed, incl. Easter-based ones); no court
  recess (Gerichtsferien were abolished).
- Deadlines: common ZPO, ArbGG, KSchG, StPO and VwGO periods, counted per § 222 ZPO /
  §§ 187 ff. BGB / §§ 42 f. StPO with the Land's holidays. Not yet checked against the
  official text or by a lawyer: every computation says so.
- Classification: Aktenzeichen, court names (also abbreviated), document types.
- Redaction: Steuer-ID, Sozialversicherungsnummer, national phone numbers.

Not yet:
- Sources: beA needs the official client and a card per lawyer; there is no open API.
  Documents from beA reach OpenBüro by upload or by forwarding for now.
- Service date: a lawyer is served by electronic acknowledgement (eEB, § 173 Abs. 3
  ZPO) on the day they sign it, which no channel tells us; the lawyer enters it.
- Knowledge server: no official legislation MCP server exists yet.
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

from . import calendar, deadlines
from .classify import classify_text, normalize_file_number
from .redaction import PATTERNS

PACK_ID = "de"


class DeutschlandPack:
    id = PACK_ID

    def sources(self) -> list[Source]:
        return []

    def deadline_rules(self) -> list[DeadlineRule]:
        return list(deadlines.RULES)

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]:
        return calendar.holidays(year, region)

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints:
        text = "\n".join(
            part for part in (item.subject, item.body_text, item.attachment_text) if part
        )
        hints = classify_text(text)
        if hints.is_official_notice or hints.document_type == "kuendigung":
            hints.suggested_rule_ids = deadlines.suggested_rules(hints.document_type, hints.court)
        return hints

    def knowledge_servers(self) -> list[MCPServerConfig]:
        return []

    def redaction_patterns(self) -> list[RedactionPattern]:
        return list(PATTERNS)

    def compute_deadline(
        self, rule_id: str, trigger_date: date, context: DeadlineContext
    ) -> DeadlineComputation:
        return deadlines.compute(rule_id, trigger_date, context)

    def estimate_service_date(self, item: InboundItemRead) -> ServiceDateEstimate | None:
        return None

    def normalize_file_number(self, value: str) -> str:
        return normalize_file_number(value)
