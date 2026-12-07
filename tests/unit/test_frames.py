from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from tests.helpers import TICKERS, TICKERS_URL, FakeSec, frame_json
from tieout.xbrl.frames import get_frame, parse_frame_period, unit_path

BASE = "https://data.sec.gov/api/xbrl/frames/us-gaap"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2024", "CY2024"),
        ("CY2024", "CY2024"),
        ("cy2024q1", "CY2024Q1"),
        ("2024 Q3", "CY2024Q3"),
        ("CY2024Q4I", "CY2024Q4I"),
        ("2024-12-31", "CY2024Q4I"),
        ("2024-05-15", "CY2024Q2I"),
    ],
)
def test_parse_frame_period(raw: str, expected: str) -> None:
    assert parse_frame_period(raw) == expected


def test_parse_frame_period_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="unrecognized frame period"):
        parse_frame_period("FY2024 H1")


def test_unit_path() -> None:
    assert unit_path("USD/shares") == "USD-per-shares"
    assert unit_path("USD") == "USD"


def _sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    # Walmart tags total revenue as Revenues and also reports contract revenue; Apple only the
    # latter. Berkshire (not in either frame) is used to check the "missing" hint.
    sec.json(
        f"{BASE}/Revenues/USD/CY2024.json",
        frame_json(
            "Revenues",
            "CY2024",
            [(104169, "Walmart Inc.", "2024-02-01", "2025-01-31", 680985000000)],
        ),
    )
    sec.json(
        f"{BASE}/RevenueFromContractWithCustomerExcludingAssessedTax/USD/CY2024.json",
        frame_json(
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "CY2024",
            [
                (104169, "Walmart Inc.", "2024-02-01", "2025-01-31", 674538000000),
                (320193, "Apple Inc.", "2023-10-01", "2024-09-28", 391035000000),
                (999999, "Unlisted Co", "2024-01-01", "2024-12-31", 5),
            ],
        ),
    )
    sec.json(
        f"{BASE}/Assets/USD/CY2024Q4I.json",
        frame_json(
            "Assets", "CY2024Q4I", [(320193, "Apple Inc.", None, "2024-12-28", 344085000000)]
        ),
    )
    return sec


@pytest.mark.anyio
async def test_priority_merge_and_sort(tmp_path: Path) -> None:
    result = await get_frame(_sec().api(tmp_path), "revenue", "2024")
    assert result.found
    assert result.period == "CY2024"
    assert result.companies_reporting == 3
    by_ticker = {r.ticker: r for r in result.rows}
    # Walmart's total revenue (Revenues) beats its contract revenue.
    assert by_ticker["WMT"].concept == "us-gaap:Revenues"
    assert by_ticker["WMT"].value == Decimal(680985000000)
    assert by_ticker["AAPL"].concept.endswith("RevenueFromContractWithCustomerExcludingAssessedTax")
    assert by_ticker[None].entity_name == "Unlisted Co"
    assert [r.value for r in result.rows] == sorted((r.value for r in result.rows), reverse=True)
    assert len(result.source_urls) == 2


@pytest.mark.anyio
async def test_ticker_filter_and_hints(tmp_path: Path) -> None:
    result = await get_frame(
        _sec().api(tmp_path), "revenue", "CY2024", tickers=["aapl", "BRK.B", "ZZZZ"], limit=5
    )
    assert [r.ticker for r in result.rows] == ["AAPL"]
    assert any("Unknown ticker 'ZZZZ'" in h for h in result.hints)
    assert any("No CY2024 value for: BRK.B" in h for h in result.hints)


@pytest.mark.anyio
async def test_limit(tmp_path: Path) -> None:
    result = await get_frame(_sec().api(tmp_path), "revenue", "2024", limit=1)
    assert len(result.rows) == 1
    assert result.companies_reporting == 3


@pytest.mark.anyio
async def test_balance_sheet_concepts_retry_as_instants(tmp_path: Path) -> None:
    result = await get_frame(_sec().api(tmp_path), "total_assets", "2024")
    assert result.found
    assert result.period == "CY2024Q4I"
    assert result.rows[0].start is None


@pytest.mark.anyio
async def test_nothing_found(tmp_path: Path) -> None:
    result = await get_frame(_sec().api(tmp_path), "us-gaap:MadeUpConcept", "2024", unit="USD")
    assert not result.found
    assert result.rows == []
    assert result.message is not None
    assert "MadeUpConcept" in result.message
