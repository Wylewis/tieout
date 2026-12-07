"""`tieout-mcp`: TieOut's six tools as an MCP server (stdio).

Every tool returns a Pydantic model, so clients get an output schema and structured content with
the provenance (URLs, accession numbers, exact periods). Two kinds of misses:

- "SEC has no such value" is an answer: `get_xbrl_fact` and `get_frame` return `found=false`
  with hints, and `tie_out` returns `unverifiable` with a reason.
- A request the caller must fix (unknown ticker or Item, a malformed period or expression)
  is a tool error whose text ends with the hints, so the model can retry.

Register it in Claude Code with the committed `.mcp.json`, or
`claude mcp add --transport stdio tieout -- uv run tieout-mcp`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from tieout import __version__
from tieout.calc.engine import FUNCTION_HELP, CalcResult, calculate
from tieout.config import Settings, get_settings
from tieout.errors import TieOutError
from tieout.filings.search import FilingSearchResult, search_filings
from tieout.filings.sections import SectionPage, SectionReader
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.verify.tieout import Claim, TieOutChecker, TieOutResult
from tieout.xbrl.facts import XbrlFactResult, get_xbrl_fact
from tieout.xbrl.frames import FrameResult, get_frame

MAX_FILINGS = 100
MAX_FRAME_ROWS = 100

INSTRUCTIONS = """\
TieOut answers questions about US-listed companies from their SEC filings and ties out every
figure to what the company reported.

- Find filings with search_filings; read Items and exhibits with get_section.
- Take reported numbers from get_xbrl_fact: exact periods, the filing, and its URL.
- Do every calculation with calculate, never in your head.
- Before stating a figure, check it with tie_out. Say which figures are verified_xbrl or
  found_in_text, and do not present an unverifiable figure as fact.
"""

SEC = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

Ticker = Annotated[
    str, Field(description="Ticker (AAPL) or CIK. Exxon Mobil's filings are under CIK 34088.")
]
Concept = Annotated[
    str,
    Field(
        description="A common metric (revenue, net_income, total_assets, eps_diluted, "
        "operating_cash_flow, ...) or an XBRL concept (us-gaap:Assets)."
    ),
]
Unit = Annotated[
    str | None, Field(description="USD, USD/shares, shares, pure. Default: the concept's own.")
]
FilingId = Annotated[str, Field(description="'CIK:ACCESSION', as search_filings returns it.")]


@dataclass(frozen=True)
class Tools:
    """What every tool call shares: one SEC client (one rate limiter, one cache) per server."""

    api: EdgarApi
    reader: SectionReader
    checker: TieOutChecker


def _tools(ctx: Context[Tools, Any]) -> Tools:
    return ctx.request_context.lifespan_context


def _explain(err: Exception) -> str:
    hints: list[str] = getattr(err, "hints", [])
    return "\n".join([str(err), *(f"hint: {h}" for h in hints)])


@contextmanager
def _caller_errors() -> Iterator[None]:
    """Turn a request the caller can fix into a tool error the model reads, hints included."""
    try:
        yield
    except TieOutError as err:
        raise ToolError(_explain(err)) from err
    except ValueError as err:  # period and unit parsers say which formats they accept
        raise ToolError(str(err)) from err


def build_server(settings: Settings | None = None) -> MCPServer[Tools]:
    @asynccontextmanager
    async def lifespan(_: MCPServer[Tools]) -> AsyncIterator[Tools]:
        async with SecClient(settings or get_settings()) as client:
            api = EdgarApi(client)
            reader = SectionReader(api)
            yield Tools(api, reader, TieOutChecker(api, reader))

    srv: MCPServer[Tools] = MCPServer(
        "tieout", instructions=INSTRUCTIONS, version=__version__, lifespan=lifespan
    )

    @srv.tool(
        name="search_filings",
        title="Search SEC filings",
        description="A company's 10-K, 10-Q and 8-K filings, newest first. Each carries a "
        "filing_id to pass to get_section, get_xbrl_fact and tie_out.",
        annotations=SEC,
    )
    async def search_filings_tool(
        ticker: Ticker,
        ctx: Context[Tools, Any],
        form: Annotated[str | None, Field(description="10-K, 10-Q or 8-K.")] = None,
        year: Annotated[int | None, Field(description="Year of the period covered.")] = None,
        include_amendments: Annotated[
            bool, Field(description="Include amended filings (10-K/A ...).")
        ] = False,
        limit: Annotated[
            int, Field(ge=1, le=MAX_FILINGS, description="At most this many filings.")
        ] = 20,
    ) -> FilingSearchResult:
        with _caller_errors():
            return await search_filings(
                _tools(ctx).api,
                ticker,
                form,
                year,
                include_amendments=include_amendments,
                limit=limit,
            )

    @srv.tool(
        title="Read a filing section",
        description="One Item of a 10-K or 10-Q (Item 7, MD&A, Risk Factors, Part II Item 1A) "
        "or an 8-K Item or exhibit (2.02, EX-99.1) as text, with tables as Markdown under "
        "ids like [Table T12] and their units. Long sections come in pages; "
        "available_items lists what the filing has.",
        annotations=SEC,
    )
    async def get_section(
        filing_id: FilingId,
        item: Annotated[str, Field(description="Item 7, MD&A, Risk Factors, 2.02, EX-99.1 ...")],
        ctx: Context[Tools, Any],
        page: Annotated[int, Field(ge=1, description="Page of a long section, from 1.")] = 1,
    ) -> SectionPage:
        with _caller_errors():
            return await _tools(ctx).reader.get_section(filing_id, item, page)

    @srv.tool(
        name="get_xbrl_fact",
        title="Get a reported XBRL value",
        description="The value a company reported to SEC for one concept and fiscal period, "
        "with its exact dates, the filing it comes from and links. Fiscal years follow the "
        "company's own naming (Walmart's FY2025 ended 2025-01-31). A restated value comes "
        "with the first-reported one in alternatives. found=false means SEC has no such "
        "value; the hints say what to try.",
        annotations=SEC,
    )
    async def get_xbrl_fact_tool(
        ticker: Ticker,
        concept: Concept,
        period: Annotated[
            str,
            Field(
                description="FY2024, Q2 2024, 2024-09-28 (an instant, for balance sheet "
                "items) or 2023-10-01..2024-09-28."
            ),
        ],
        ctx: Context[Tools, Any],
        unit: Unit = None,
        filing_id: Annotated[
            str | None, Field(description="Only values reported in this filing.")
        ] = None,
        policy: Annotated[
            Literal["latest", "original"],
            Field(description="latest: as most recently reported; original: as first filed."),
        ] = "latest",
    ) -> XbrlFactResult:
        with _caller_errors():
            return await get_xbrl_fact(
                _tools(ctx).api,
                ticker,
                concept,
                period,
                unit=unit,
                filing_id=filing_id,
                policy=policy,
            )

    @srv.tool(
        name="get_frame",
        title="Compare companies",
        description="One concept across companies for a calendar period, from SEC frames. "
        "Frames use calendar periods and may carry a rounded figure from a proxy or "
        "8-K, so confirm one company's number with get_xbrl_fact.",
        annotations=SEC,
    )
    async def get_frame_tool(
        concept: Concept,
        period: Annotated[
            str, Field(description="CY2024, CY2024Q1, or CY2024Q4I (instant, quarter end).")
        ],
        ctx: Context[Tools, Any],
        unit: Unit = None,
        tickers: Annotated[
            list[str] | None, Field(description="Only these companies. Default: the largest.")
        ] = None,
        limit: Annotated[
            int, Field(ge=1, le=MAX_FRAME_ROWS, description="At most this many companies.")
        ] = 20,
    ) -> FrameResult:
        with _caller_errors():
            return await get_frame(
                _tools(ctx).api, concept, period, unit=unit, tickers=tickers, limit=limit
            )

    @srv.tool(
        name="calculate",
        title="Calculate exactly",
        description="Exact decimal arithmetic with every step shown. Numbers, variable "
        f"names, + - * / ** and parentheses, and {FUNCTION_HELP}. Percentages are numbers "
        "(12.5), not '12.5%'. Pass reported values as variables to keep them exact.",
        annotations=LOCAL,
    )
    async def calculate_tool(
        expression: Annotated[
            str, Field(description="e.g. pct_change(rev23, rev24) or (a - b) / b * 100")
        ],
        variables: Annotated[
            dict[str, Decimal] | None,
            Field(description="Name to value, e.g. {'rev24': '391035000000'}."),
        ] = None,
    ) -> CalcResult:
        with _caller_errors():
            return calculate(expression, variables)

    @srv.tool(
        title="Tie out a figure",
        description="Check a figure against what the company reported: verified_xbrl (an "
        "XBRL value agrees at the precision shown), found_in_text (printed in the cited "
        "filing, no XBRL value to compare), or unverifiable, with a reason (contradicted, "
        "scale_mismatch, sign_mismatch, period_mismatch, no_evidence, ...) and the evidence. "
        "Give concept and period to check XBRL, filing_id to check the text, and a "
        "derivation for a computed figure.",
        annotations=SEC,
    )
    async def tie_out(
        claim: Annotated[Claim, Field(description="The figure and where it is said to come from.")],
        ctx: Context[Tools, Any],
    ) -> TieOutResult:
        with _caller_errors():
            return await _tools(ctx).checker.check(claim)

    return srv


def main() -> None:
    build_server().run("stdio")
