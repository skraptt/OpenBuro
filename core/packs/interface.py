"""The contract every jurisdiction pack implements (see docs/writing-a-pack.md).

The core never contains country-specific logic: deadlines, holidays, official
channels and document conventions all come from packs through this interface.
These types are a first version; M3 (deadline engine) will refine DeadlineRule.
"""

import enum
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from core.inbound.schemas import InboundItemRead


class Source(BaseModel):
    """An official channel that delivers documents, e.g. e-Tebligat/KEP or beA."""

    id: str  # unique within the pack, e.g. "e-tebligat"
    name: str
    description: str = ""


class DurationUnit(enum.StrEnum):
    DAYS = "days"
    WEEKS = "weeks"
    MONTHS = "months"
    YEARS = "years"


class DeadlineExample(BaseModel):
    """A hand-computed case: the pack conformance check recomputes it on every run."""

    trigger: date
    due: date
    court_recess_exempt: bool = False
    region: str | None = None
    note: str = ""


class DeadlineRule(BaseModel):
    """How one procedural deadline is computed."""

    id: str  # unique within the pack, e.g. "hmk.istinaf"
    title: str
    legal_basis: str  # citation, e.g. "HMK m. 345"
    trigger: str  # the event that starts the period, e.g. "service_of_judgment"
    length: int = Field(gt=0)
    unit: DurationUnit
    # "after": the act must happen within the period after the trigger (most deadlines).
    # "before": at the latest this long before the trigger (e.g. a hearing date).
    direction: Literal["after", "before"] = "after"
    # "calendar" days, or "business" days (only working days count).
    counting: Literal["calendar", "business"] = "calendar"
    # Pack-specific counting rules (which law's counting and recess rules apply, ...).
    params: dict[str, Any] = Field(default_factory=dict)
    # Where the legal text can be read, and who checked the rule against it.
    source_url: str | None = None
    verified_by: str | None = None  # a lawyer of the jurisdiction, e.g. "Av. Ad Soyad"
    verified_on: date | None = None
    examples: list[DeadlineExample] = Field(default_factory=list)


class DeadlineContext(BaseModel):
    """Facts about the matter that change how a deadline is counted."""

    # The matter is not subject to the court recess (e.g. TR: HMK m. 103 exceptions,
    # detained defendants in criminal cases). Set by the lawyer on the matter.
    court_recess_exempt: bool = False
    region: str | None = None


class DeadlineComputation(BaseModel):
    """A computed deadline with the reasoning behind it, for the lawyer to check.

    ``steps`` explain the calculation in the pack's language; ``warnings`` list every
    assumption or open legal question. When in doubt a pack returns the EARLIER date.
    """

    pack_id: str
    rule_id: str
    rule_title: str
    legal_basis: str
    trigger_date: date
    due_date: date
    steps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # Set by the core from the rule: has a lawyer checked this rule? (Not the pack's call.)
    rule_verified: bool = False


class ServiceDateEstimate(BaseModel):
    """A guess of when a document was legally served, from how it reached the firm."""

    date: date
    explanation: str  # shown to the lawyer as a warning: the guess must be verified


class HolidayKind(enum.StrEnum):
    PUBLIC = "public"
    HALF_DAY = "half_day"  # e.g. arife afternoon
    COURT_RECESS = "court_recess"  # e.g. adli tatil


class Holiday(BaseModel):
    """A day or a period on which courts/authorities are closed or deadlines are affected."""

    name: str
    start: date
    end: date  # inclusive; equal to start for a single day
    kind: HolidayKind
    region: str | None = None  # e.g. a German Bundesland; None = nationwide


class ClassificationHints(BaseModel):
    """What a pack can tell the inbound pipeline about an item."""

    document_type: str | None = None
    is_official_notice: bool = False
    court: str | None = None
    # File numbers found in the item, keyed like Matter.file_numbers, e.g. {"esas": "2026/123"}.
    file_numbers: dict[str, str] = Field(default_factory=dict)
    suggested_rule_ids: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class RedactionPattern:
    """Personal data to replace with a placeholder before text is sent to a model.

    ``kind`` becomes the placeholder label (``[KIND_1]``): upper-case ASCII letters only.
    ``validate`` can reject false positives, e.g. by checking a check digit.
    """

    kind: str
    pattern: re.Pattern[str]
    validate: Callable[[str], bool] | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z]+", self.kind):
            raise ValueError(f"redaction kind must be upper-case letters: {self.kind!r}")


class MCPServerConfig(BaseModel):
    """A knowledge server (legislation, case law) the AI assistant may query.

    The assistant connects to ``http`` servers (Streamable HTTP). Only what the model
    writes as a tool call is sent there: search terms with personal data already
    replaced by placeholders, never documents.
    """

    name: str = Field(pattern=r"^[a-z0-9-]{1,32}$")
    transport: Literal["stdio", "http"]
    command: list[str] = Field(default_factory=list)  # for stdio
    url: str | None = None  # for http
    # Extra HTTP headers, e.g. an Authorization token from the environment. Never logged.
    headers: dict[str, str] = Field(default_factory=dict, repr=False)
    title: str = ""  # shown to the lawyer, e.g. "Türk Mevzuat"


@runtime_checkable
class JurisdictionPack(Protocol):
    id: str

    def sources(self) -> list[Source]: ...

    def deadline_rules(self) -> list[DeadlineRule]: ...

    def holidays(self, year: int, region: str | None = None) -> list[Holiday]: ...

    def classify_hints(self, item: InboundItemRead) -> ClassificationHints: ...

    def knowledge_servers(self) -> list[MCPServerConfig]: ...

    def redaction_patterns(self) -> list[RedactionPattern]: ...

    def compute_deadline(
        self, rule_id: str, trigger_date: date, context: DeadlineContext
    ) -> DeadlineComputation:
        """Compute a deadline. Raises KeyError for an unknown rule id."""
        ...

    def estimate_service_date(self, item: InboundItemRead) -> ServiceDateEstimate | None:
        """When was this item legally served? None if the pack cannot tell."""
        ...

    def normalize_file_number(self, value: str) -> str:
        """Canonical form of an official file number, so that equal numbers compare equal."""
        ...
