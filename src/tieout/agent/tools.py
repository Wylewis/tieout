"""The agent's tools: the functions the MCP server exposes, minus tie_out.

The agent calls them in-process, with the same descriptions and argument types as the MCP tools
(`tieout.tool_args`). tie_out is left out on purpose: checking figures is the orchestrator's
step, after the model has answered, so a run without the verifier is a clean ablation.

A request the model can fix (unknown ticker or Item, a malformed period) comes back as a failed
tool result with the hints. It does not use up a retry budget: the run's request limit bounds
repeated misses.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from pydantic_ai import RunContext, Tool
from pydantic_ai.exceptions import ToolFailed

from tieout import tool_args
from tieout.agent.trace import Tracer
from tieout.calc.engine import calculate as calculate_exactly
from tieout.errors import TieOutError, explain
from tieout.filings.search import search_filings as find_filings
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.edgar import EdgarApi
from tieout.tool_args import (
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
from tieout.xbrl.facts import get_xbrl_fact as fetch_fact
from tieout.xbrl.frames import get_frame as fetch_frame

AGENT_MAX_FILINGS = 10  # enough to pick one; the model narrows with form and year


@dataclass
class AgentDeps:
    api: EdgarApi
    reader: SectionReader
    searcher: FilingSearcher
    tracer: Tracer


async def _traced(
    ctx: RunContext[AgentDeps],
    name: str,
    args: dict[str, Any],
    job: Callable[[], Awaitable[BaseModel]],
) -> dict[str, Any]:
    at, started = datetime.now(UTC), time.perf_counter()
    try:
        result = await job()
    except (TieOutError, ValueError) as err:
        message = explain(err)
        ctx.deps.tracer.tool(
            name, args, at=at, seconds=time.perf_counter() - started, error=message
        )
        raise ToolFailed(message) from err
    ctx.deps.tracer.tool(name, args, at=at, seconds=time.perf_counter() - started)
    return result.model_dump(mode="json", exclude_none=True)


async def search_filings(
    ctx: RunContext[AgentDeps],
    ticker: Ticker,
    form: Form = None,
    year: Year = None,
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return await find_filings(ctx.deps.api, ticker, form, year, limit=AGENT_MAX_FILINGS)

    return await _traced(ctx, "search_filings", {"ticker": ticker, "form": form, "year": year}, job)


async def get_section(
    ctx: RunContext[AgentDeps], filing_id: FilingId, item: Item, page: Page = 1
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return await ctx.deps.reader.get_section(filing_id, item, page)

    args = {"filing_id": filing_id, "item": item, "page": page}
    return await _traced(ctx, "get_section", args, job)


async def search_filing(
    ctx: RunContext[AgentDeps], filing_id: FilingId, query: Query, k: Hits = 5
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return await ctx.deps.searcher.search(filing_id, query, k)

    args = {"filing_id": filing_id, "query": query, "k": k}
    return await _traced(ctx, "search_filing", args, job)


async def get_xbrl_fact(  # noqa: PLR0917 - the tool's arguments, as MCP has them
    ctx: RunContext[AgentDeps],
    ticker: Ticker,
    concept: Concept,
    period: FactPeriod,
    unit: Unit = None,
    filing_id: FactFiling = None,
    policy: Policy = "latest",
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return await fetch_fact(
            ctx.deps.api, ticker, concept, period, unit=unit, filing_id=filing_id, policy=policy
        )

    args = {"ticker": ticker, "concept": concept, "period": period, "unit": unit}
    return await _traced(ctx, "get_xbrl_fact", {**args, "filing_id": filing_id}, job)


async def get_frame(  # noqa: PLR0917 - the tool's arguments, as MCP has them
    ctx: RunContext[AgentDeps],
    concept: Concept,
    period: FramePeriod,
    unit: Unit = None,
    tickers: FrameTickers = None,
    limit: FrameLimit = 20,
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return await fetch_frame(
            ctx.deps.api, concept, period, unit=unit, tickers=tickers, limit=limit
        )

    args = {"concept": concept, "period": period, "tickers": tickers}
    return await _traced(ctx, "get_frame", args, job)


async def calculate(
    ctx: RunContext[AgentDeps], expression: Expression, variables: Variables = None
) -> dict[str, Any]:
    async def job() -> BaseModel:
        return calculate_exactly(expression, variables)

    args = {
        "expression": expression,
        "variables": {k: str(v) for k, v in (variables or {}).items()},
    }
    return await _traced(ctx, "calculate", args, job)


def build_tools(*, calc: bool = True) -> list[Tool[AgentDeps]]:
    """The agent's tools; `calc=False` leaves out calculate (the no-calculator ablation)."""
    tools: list[Tool[AgentDeps]] = [
        Tool(search_filings, description=tool_args.SEARCH_FILINGS),
        Tool(search_filing, description=tool_args.SEARCH_FILING),
        Tool(get_section, description=tool_args.GET_SECTION),
        Tool(get_xbrl_fact, description=tool_args.GET_XBRL_FACT),
        Tool(get_frame, description=tool_args.GET_FRAME),
    ]
    if calc:
        tools.append(Tool(calculate, description=tool_args.CALCULATE))
    return tools
