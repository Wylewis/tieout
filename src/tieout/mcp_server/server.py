"""`tieout-mcp`: TieOut's seven tools as an MCP server (stdio).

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
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from tieout import __version__, tool_args
from tieout.calc.engine import CalcResult, calculate
from tieout.config import Settings, get_settings
from tieout.errors import TieOutError, explain
from tieout.filings.search import FilingSearchResult, search_filings
from tieout.filings.sections import SectionPage, SectionReader
from tieout.retrieval.search import FilingSearcher, FilingSearchHits
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.tool_args import (
    MAX_FILINGS,
    Concept,
    Expression,
    FactFiling,
    FactPeriod,
    FilingId,
    Form,
    FrameLimit,
    FramePeriod,
    FrameTickers,
    Hits,
    Item,
    Page,
    Policy,
    Query,
    Ticker,
    Unit,
    Variables,
    Year,
)
from tieout.verify.tieout import Claim, TieOutChecker, TieOutResult
from tieout.xbrl.facts import XbrlFactResult, get_xbrl_fact
from tieout.xbrl.frames import FrameResult, get_frame

INSTRUCTIONS = """\
TieOut answers questions about US-listed companies from their SEC filings and ties out every
figure to what the company reported.

- Find filings with search_filings; find passages with search_filing and read Items and
  exhibits with get_section.
- Take reported numbers from get_xbrl_fact: exact periods, the filing, and its URL.
- Do every calculation with calculate, never in your head.
- Before stating a figure, check it with tie_out. Say which figures are verified_xbrl or
  found_in_text, and do not present an unverifiable figure as fact.
"""

SEC = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


@dataclass(frozen=True)
class Tools:
    """What every tool call shares: one SEC client (one rate limiter, one cache) per server."""

    api: EdgarApi
    reader: SectionReader
    checker: TieOutChecker
    searcher: FilingSearcher


def _tools(ctx: Context[Tools, Any]) -> Tools:
    return ctx.request_context.lifespan_context


@contextmanager
def _caller_errors() -> Iterator[None]:
    """Turn a request the caller can fix into a tool error the model reads, hints included."""
    try:
        yield
    except TieOutError as err:
        raise ToolError(explain(err)) from err
    except ValueError as err:  # period and unit parsers say which formats they accept
        raise ToolError(str(err)) from err


def build_server(settings: Settings | None = None) -> MCPServer[Tools]:
    config = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_: MCPServer[Tools]) -> AsyncIterator[Tools]:
        async with SecClient(config) as client:
            api = EdgarApi(client)
            reader = SectionReader(api)
            searcher = FilingSearcher(
                reader,
                mode=config.retrieval_mode,
                embedder=config.embedder,
                cache_dir=config.cache_dir,
            )
            yield Tools(api, reader, TieOutChecker(api, reader), searcher)

    srv: MCPServer[Tools] = MCPServer(
        "tieout", instructions=INSTRUCTIONS, version=__version__, lifespan=lifespan
    )

    @srv.tool(
        name="search_filings",
        title="Search SEC filings",
        description=tool_args.SEARCH_FILINGS,
        annotations=SEC,
    )
    async def search_filings_tool(
        ticker: Ticker,
        ctx: Context[Tools, Any],
        form: Form = None,
        year: Year = None,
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
        description=tool_args.GET_SECTION,
        annotations=SEC,
    )
    async def get_section(
        filing_id: FilingId,
        item: Item,
        ctx: Context[Tools, Any],
        page: Page = 1,
    ) -> SectionPage:
        with _caller_errors():
            return await _tools(ctx).reader.get_section(filing_id, item, page)

    @srv.tool(
        name="search_filing",
        title="Search one filing",
        description=tool_args.SEARCH_FILING,
        annotations=SEC,
    )
    async def search_filing(
        filing_id: FilingId,
        query: Query,
        ctx: Context[Tools, Any],
        k: Hits = 5,
    ) -> FilingSearchHits:
        with _caller_errors():
            return await _tools(ctx).searcher.search(filing_id, query, k)

    @srv.tool(
        name="get_xbrl_fact",
        title="Get a reported XBRL value",
        description=tool_args.GET_XBRL_FACT,
        annotations=SEC,
    )
    async def get_xbrl_fact_tool(
        ticker: Ticker,
        concept: Concept,
        period: FactPeriod,
        ctx: Context[Tools, Any],
        unit: Unit = None,
        filing_id: FactFiling = None,
        policy: Policy = "latest",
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
        description=tool_args.GET_FRAME,
        annotations=SEC,
    )
    async def get_frame_tool(
        concept: Concept,
        period: FramePeriod,
        ctx: Context[Tools, Any],
        unit: Unit = None,
        tickers: FrameTickers = None,
        limit: FrameLimit = 20,
    ) -> FrameResult:
        with _caller_errors():
            return await get_frame(
                _tools(ctx).api, concept, period, unit=unit, tickers=tickers, limit=limit
            )

    @srv.tool(
        name="calculate",
        title="Calculate exactly",
        description=tool_args.CALCULATE,
        annotations=LOCAL,
    )
    async def calculate_tool(
        expression: Expression,
        variables: Variables = None,
    ) -> CalcResult:
        with _caller_errors():
            return calculate(expression, variables)

    @srv.tool(
        title="Tie out a figure",
        description=tool_args.TIE_OUT,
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
