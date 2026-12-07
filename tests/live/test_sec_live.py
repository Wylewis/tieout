"""Checks against the real SEC API. Deselected by default; run with `uv run pytest -m live`.

They need SEC_USER_AGENT in .env and make a handful of requests (well under SEC's limits).
Expected values are the companies' audited, reported figures.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest

from tieout.config import Settings
from tieout.filings.search import search_filings
from tieout.filings.sections import SectionReader
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.xbrl.facts import get_xbrl_fact
from tieout.xbrl.frames import get_frame

pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[EdgarApi]:
    settings = Settings(cache_dir=tmp_path)
    settings.require_user_agent()
    async with SecClient(settings) as client:
        yield EdgarApi(client)


@pytest.mark.parametrize(
    ("ticker", "period", "expected"),
    [
        ("AAPL", "FY2024", Decimal(391_035_000_000)),  # fiscal year ended 2024-09-28
        ("MSFT", "FY2024", Decimal(245_122_000_000)),  # fiscal year ended 2024-06-30
    ],
)
async def test_annual_revenue(api: EdgarApi, ticker: str, period: str, expected: Decimal) -> None:
    result = await get_xbrl_fact(api, ticker, "revenue", period)
    assert result.found, result.hints
    assert result.value == expected
    assert result.form is not None
    assert result.form.startswith("10-K")


async def test_latest_10k_sections(api: EdgarApi) -> None:
    latest = (await search_filings(api, "AAPL", "10-K", limit=1)).filings[0]
    reader = SectionReader(api)
    mda = await reader.get_section(latest.filing_id, "MD&A")
    assert mda.item == "7"
    assert {"1", "1A", "7", "8"} <= set(mda.available_items)
    statements = await reader.get_section(latest.filing_id, "Item 8")
    assert statements.table_ids


async def test_frame(api: EdgarApi) -> None:
    result = await get_frame(api, "revenue", "CY2024", tickers=["AAPL", "MSFT"])
    assert {r.ticker for r in result.rows} == {"AAPL", "MSFT"}
