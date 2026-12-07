"""The MCP server, called the way an MCP client calls it, on recorded SEC data (offline).

Most tests connect in-process; one starts `python -m tieout.mcp_server` and talks to it over
stdio, as Claude Code does with `.mcp.json`.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp import StdioServerParameters
from mcp.client import Client

from tieout.config import Settings
from tieout.mcp_server.server import build_server

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"
TOOLS = {
    "search_filings",
    "get_section",
    "search_filing",
    "get_xbrl_fact",
    "get_frame",
    "calculate",
    "tie_out",
}
REV24 = {"ticker": "AAPL", "concept": "revenue", "period": "FY2024"}

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client() -> AsyncIterator[Client]:
    settings = Settings(
        _env_file=None,
        sec_user_agent="tieout-tests",
        cache_dir=FIXTURES,
        offline=True,
        retrieval_mode="bm25",  # no model downloads in tests
    )
    async with Client(build_server(settings)) as connected:
        yield connected


async def call(client: Client, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    content: dict[str, Any] | None = result.structured_content
    assert content is not None
    return content


async def error_text(client: Client, tool: str, arguments: dict[str, Any]) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    return " ".join(getattr(c, "text", "") for c in result.content)


async def test_lists_seven_described_read_only_tools(client: Client) -> None:
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == TOOLS
    for tool in tools.values():
        assert tool.title, tool.name
        assert tool.description, tool.name
        assert tool.output_schema, tool.name
        assert tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint, tool.name
        for name, schema in tool.input_schema["properties"].items():
            assert schema.get("description"), f"{tool.name}.{name} has no description"
    annotations = tools["calculate"].annotations
    assert annotations is not None
    assert annotations.open_world_hint is False  # it never calls SEC


async def test_search_then_read_a_section(client: Client) -> None:
    found = await call(client, "search_filings", {"ticker": "AAPL", "form": "10-K", "limit": 1})
    filing_id = found["filings"][0]["filing_id"]
    page = await call(client, "get_section", {"filing_id": filing_id, "item": "Item 7"})
    assert page["filing_id"] == filing_id
    assert page["title"].startswith("Management")
    assert page["text"]
    assert page["page"] == 1
    assert page["source_url"].startswith("https://www.sec.gov/Archives/edgar/data/320193/")


async def test_search_filing_finds_the_passage_with_its_item(client: Client) -> None:
    found = await call(client, "search_filings", {"ticker": "AAPL", "form": "10-K", "limit": 1})
    filing_id = found["filings"][0]["filing_id"]
    result = await call(
        client,
        "search_filing",
        {"filing_id": filing_id, "query": "total net sales by reportable segment", "k": 3},
    )
    assert result["mode"] == "bm25"
    assert result["total_chunks"] > 100
    assert len(result["hits"]) == 3
    assert any("Americas" in hit["text"] for hit in result["hits"])
    assert all(hit["source_url"].startswith("https://www.sec.gov/") for hit in result["hits"])


async def test_get_xbrl_fact_returns_the_value_with_its_period_and_source(client: Client) -> None:
    fact = await call(client, "get_xbrl_fact", REV24)
    assert fact["found"]
    assert Decimal(fact["value"]) == Decimal(391_035_000_000)
    assert (fact["period_start"], fact["period_end"]) == ("2023-10-01", "2024-09-28")
    assert fact["filing_id"].startswith("320193:")
    assert fact["source_url"].startswith("https://data.sec.gov/api/xbrl/companyconcept/")
    assert fact["filing_url"].startswith("https://www.sec.gov/Archives/edgar/data/320193/")


async def test_no_value_is_an_answer_not_an_error(client: Client) -> None:
    fact = await call(client, "get_xbrl_fact", {**REV24, "period": "FY2030"})
    assert not fact["found"]
    assert fact["hints"]


async def test_get_frame_compares_companies(client: Client) -> None:
    frame = await call(
        client, "get_frame", {"concept": "revenue", "period": "CY2024", "tickers": ["AAPL"]}
    )
    assert [(r["ticker"], Decimal(r["value"])) for r in frame["rows"]] == [
        ("AAPL", Decimal(391_035_000_000))
    ]


async def test_calculate_is_exact_and_shows_its_steps(client: Client) -> None:
    variables = {"old": "383285000000", "new": "391035000000"}
    result = await call(
        client, "calculate", {"expression": "pct_change(old, new)", "variables": variables}
    )
    assert Decimal(result["value"]) == Decimal("2.021994077514121345734897008753278")
    assert result["steps"]


@pytest.mark.parametrize(
    ("text", "period", "status", "reason"),
    [
        ("$391.0 billion", "FY2024", "verified_xbrl", "match"),
        ("$394.9 billion", "FY2024", "unverifiable", "contradicted"),
        ("$391.0 billion", "FY2023", "unverifiable", "period_mismatch"),
    ],
)
async def test_tie_out(client: Client, text: str, period: str, status: str, reason: str) -> None:
    claim = {"text": text, "entity": "AAPL", "concept": "revenue", "period": period}
    result = await call(client, "tie_out", {"claim": claim})
    assert (result["status"], result["reason"]) == (status, reason)
    assert result["evidence"]


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("search_filings", {"ticker": "NOPE"}, "hint: Use the exchange ticker"),
        ("get_xbrl_fact", {**REV24, "period": "next year"}, "Use FY2024, Q2 2024"),
        ("calculate", {"expression": "__import__('os')"}, "hint: abs(x)"),
        ("calculate", {"expression": "1 / 0"}, "division by zero"),
        ("search_filings", {"ticker": "AAPL", "limit": 0}, "limit"),
    ],
)
async def test_requests_to_fix_are_tool_errors_with_hints(
    client: Client, tool: str, arguments: dict[str, Any], expected: str
) -> None:
    assert expected in await error_text(client, tool, arguments)


async def test_runs_over_stdio(tmp_path: Path) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tieout.mcp_server"],
        env={
            "TIEOUT_OFFLINE": "true",
            "TIEOUT_CACHE_DIR": str(FIXTURES),
            "TIEOUT_RETRIEVAL_MODE": "bm25",
        },
        cwd=tmp_path,  # no .env here: the server reads only what this test passes
    )
    async with Client(server) as stdio:
        assert {t.name for t in (await stdio.list_tools()).tools} == TOOLS
        fact = await call(stdio, "get_xbrl_fact", REV24)
        assert Decimal(fact["value"]) == Decimal(391_035_000_000)
