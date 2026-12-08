"""MCP server: procedural deadlines and court calendars from the jurisdiction packs.

It needs no database, no login and no client data: it answers questions such as
"service on 3 July, HMK appeal: what is the last day?" from the installed packs, so
any MCP client (an AI assistant on a lawyer's laptop) can use it. Every answer is a
proposal for the lawyer to check, never legal advice.

Run it with ``python -m core.deadline_mcp`` (stdio, for desktop clients) or
``python -m core.deadline_mcp --http --port 8765`` (Streamable HTTP, binds to
127.0.0.1 unless ``--host`` says otherwise).
"""

import argparse
from datetime import date
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from core.config import Settings
from core.deadlines.service import compute_with
from core.errors import NotFoundError
from core.packs.interface import DeadlineComputation, DeadlineContext, Holiday
from core.packs.loader import LoadedPack, discover

NOTICE = (
    "Computed by OpenBüro from the rules of a jurisdiction pack. A proposal for a lawyer "
    "to verify against the law and the facts of the case, not legal advice."
)
INSTRUCTIONS = f"""\
Procedural deadlines and court calendars (public holidays, court recess) per jurisdiction.
Start with list_packs, then list_deadline_rules to find the rule id, then compute_deadline.
Always show the user the due date together with the steps, every warning, whether the rule
was verified by a lawyer, and this notice: {NOTICE}
Steps and warnings are written in the pack's language because they quote the law."""
READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
MIN_YEAR, MAX_YEAR = 1990, 2100


class PackInfo(BaseModel):
    id: str
    name: str
    country: str
    languages: list[str]
    timezone: str
    version: str
    rule_count: int


class RuleInfo(BaseModel):
    id: str
    title: str
    legal_basis: str
    trigger: str
    length: int
    unit: str
    direction: str
    counting: str
    verified_by_lawyer: bool
    source_url: str | None


class DeadlineAnswer(BaseModel):
    computation: DeadlineComputation
    notice: str = NOTICE


class HolidayList(BaseModel):
    pack_id: str
    year: int
    region: str | None
    holidays: list[Holiday]
    notice: str = NOTICE


def create_server(packs: dict[str, LoadedPack]) -> MCPServer:
    """The server for an already loaded set of packs (tests pass their own)."""
    server = MCPServer(name="openburo-deadlines", instructions=INSTRUCTIONS)

    def pack(pack_id: str) -> LoadedPack:
        loaded = packs.get(pack_id)
        if loaded is None:
            raise ToolError(
                f"unknown pack {pack_id!r}; installed: {', '.join(sorted(packs)) or 'none'}"
            )
        return loaded

    @server.tool(annotations=READ_ONLY)
    def list_packs() -> list[PackInfo]:
        """The installed jurisdictions (e.g. "tr" for Türkiye) and how many rules each has."""
        return [
            PackInfo(
                id=p.manifest.id,
                name=p.manifest.name,
                country=p.manifest.country,
                languages=p.manifest.languages,
                timezone=p.manifest.timezone,
                version=p.manifest.version,
                rule_count=len(p.pack.deadline_rules()),
            )
            for p in packs.values()
        ]

    @server.tool(annotations=READ_ONLY)
    def list_deadline_rules(
        pack_id: str,
        query: Annotated[
            str | None,
            Field(description="Optional words matched against id, title and legal basis"),
        ] = None,
    ) -> list[RuleInfo]:
        """The deadline rules of one pack, e.g. "hmk.istinaf" (HMK m. 345)."""
        words = (query or "").casefold().split()
        result = []
        for rule in pack(pack_id).pack.deadline_rules():
            text = f"{rule.id} {rule.title} {rule.legal_basis} {rule.trigger}".casefold()
            if all(w in text for w in words):
                result.append(
                    RuleInfo(
                        id=rule.id,
                        title=rule.title,
                        legal_basis=rule.legal_basis,
                        trigger=rule.trigger,
                        length=rule.length,
                        unit=rule.unit.value,
                        direction=rule.direction,
                        counting=rule.counting,
                        verified_by_lawyer=bool(rule.verified_by),
                        source_url=rule.source_url,
                    )
                )
        return result

    @server.tool(annotations=READ_ONLY)
    def compute_deadline(
        pack_id: str,
        rule_id: str,
        trigger_date: Annotated[
            date, Field(description="The day the period starts from, e.g. the service date")
        ],
        court_recess_exempt: Annotated[
            bool,
            Field(description="The case is not subject to the court recess (e.g. urgent matters)"),
        ] = False,
        region: Annotated[
            str | None, Field(description="Region for regional holidays, if the pack has any")
        ] = None,
    ) -> DeadlineAnswer:
        """The last day of a procedural deadline, with the counting steps and warnings.

        Where the law leaves room, the pack returns the EARLIER date and says why.
        """
        loaded = pack(pack_id)
        context = DeadlineContext(court_recess_exempt=court_recess_exempt, region=region)
        try:
            computation = compute_with(loaded.pack, pack_id, rule_id, trigger_date, context)
        except NotFoundError as exc:
            raise ToolError(
                f"unknown rule {rule_id!r} in pack {pack_id!r}; see list_deadline_rules"
            ) from exc
        return DeadlineAnswer(computation=computation)

    @server.tool(annotations=READ_ONLY)
    def list_holidays(
        pack_id: str,
        year: Annotated[int, Field(ge=MIN_YEAR, le=MAX_YEAR)],
        region: str | None = None,
    ) -> HolidayList:
        """Public holidays, half days and the court recess of one year."""
        days = sorted(pack(pack_id).pack.holidays(year, region), key=lambda h: (h.start, h.end))
        return HolidayList(pack_id=pack_id, year=year, region=region, holidays=days)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m core.deadline_mcp", description=__doc__)
    parser.add_argument("--http", action="store_true", help="Streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    settings = Settings()
    server = create_server(discover(settings.packs_dir, settings.enabled_pack_ids()))
    transport: Literal["stdio", "streamable-http"] = "streamable-http" if args.http else "stdio"
    if transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=args.host, port=args.port)
