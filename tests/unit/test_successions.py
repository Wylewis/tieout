"""A ticker that moved to a new registrant (ExxonMobil's 2026 holding-company reorganization):
lookups by the predecessor's CIK work, and misses on the successor point to it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import TICKERS_URL, FakeSec, company_facts, fact, frame_json, submissions
from tieout.errors import NotFoundError
from tieout.filings.search import search_filings
from tieout.sec.successions import SUCCESSIONS
from tieout.xbrl.facts import get_xbrl_fact
from tieout.xbrl.frames import get_frame

NEW, OLD = 2115436, 34088
TICKERS = {
    "fields": ["cik", "name", "ticker", "exchange"],
    "data": [[NEW, "ExxonMobil Holdings Corp", "XOM", "NYSE"]],  # the old CIK is no longer listed
}
HINT = f"pass {OLD} instead of the ticker"


def _sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    q3 = ("0002115436-26-000012", "10-Q", "2026-11-02", "2026-09-30", "xom-20260930.htm")
    sec.json(
        "https://data.sec.gov/submissions/CIK0002115436.json",
        submissions(NEW, "ExxonMobil Holdings Corp", [q3], fiscal_year_end="1231"),
    )
    k24 = ("0000034088-25-000010", "10-K", "2025-02-19", "2024-12-31", "xom-20241231.htm")
    sec.json(
        "https://data.sec.gov/submissions/CIK0000034088.json",
        submissions(OLD, "EXXON MOBIL CORP", [k24], fiscal_year_end="1231"),
    )
    sec.json(
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0002115436.json",
        company_facts(
            NEW,
            "ExxonMobil Holdings Corp",
            {
                "us-gaap:Revenues": {
                    "USD": [
                        fact(
                            "2026-09-30",
                            83_000_000_000,
                            start="2026-07-01",
                            accn=q3[0],
                            fy=2026,
                            fp="Q3",
                            form="10-Q",
                            filed="2026-11-02",
                        )
                    ]
                }
            },
        ),
    )
    sec.json(
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000034088.json",
        company_facts(
            OLD,
            "EXXON MOBIL CORP",
            {
                "us-gaap:Revenues": {
                    "USD": [
                        fact(
                            "2024-12-31",
                            349_585_000_000,
                            start="2024-01-01",
                            accn=k24[0],
                            filed="2025-02-19",
                        )
                    ]
                }
            },
        ),
    )
    sec.json(
        "https://data.sec.gov/api/xbrl/frames/us-gaap/Revenues/USD/CY2024.json",
        frame_json(
            "Revenues",
            "CY2024",
            [(OLD, "EXXON MOBIL CORP", "2024-01-01", "2024-12-31", 349_585_000_000)],
        ),
    )
    return sec


def test_succession_source_is_the_successor_filing() -> None:
    succession = SUCCESSIONS[NEW]
    assert succession.predecessor_cik == OLD
    assert f"/edgar/data/{NEW}/" in succession.source_url
    assert "8k12b" in succession.source_url


@pytest.mark.anyio
async def test_unlisted_cik_resolves_from_submissions(tmp_path: Path) -> None:
    api = _sec().api(tmp_path)
    company = await api.resolve(str(OLD))
    assert (company.cik, company.ticker, company.name) == (OLD, "CIK34088", "EXXON MOBIL CORP")
    assert (await api.resolve("CIK0000034088")).cik == OLD
    assert (await api.resolve("xom")).cik == NEW
    with pytest.raises(NotFoundError, match="unknown CIK"):
        await api.resolve("999999999")


@pytest.mark.anyio
async def test_successor_misses_point_to_the_predecessor(tmp_path: Path) -> None:
    api = _sec().api(tmp_path)
    miss = await get_xbrl_fact(api, "XOM", "revenue", "FY2024")
    assert not miss.found
    assert any(HINT in h for h in miss.hints)
    no_concept = await get_xbrl_fact(api, "XOM", "total_assets", "FY2024")
    assert any(HINT in h for h in no_concept.hints)

    old = await get_xbrl_fact(api, str(OLD), "revenue", "FY2024")
    assert old.found
    assert old.cik == OLD
    assert old.entity_name == "EXXON MOBIL CORP"  # attributed to the registrant that filed it

    listing = await search_filings(api, "XOM", "10-K")
    assert listing.filings == []
    assert any(HINT in h for h in listing.hints)
    assert (await search_filings(api, str(OLD), "10-K")).filings[0].ticker == "CIK34088"


@pytest.mark.anyio
async def test_frame_filters_by_cik_and_hints_for_successors(tmp_path: Path) -> None:
    api = _sec().api(tmp_path)
    by_ticker = await get_frame(api, "us-gaap:Revenues", "CY2024", tickers=["XOM"])
    assert by_ticker.rows == []
    assert any(HINT in h for h in by_ticker.hints)
    by_cik = await get_frame(api, "us-gaap:Revenues", "CY2024", tickers=[str(OLD)])
    assert [r.cik for r in by_cik.rows] == [OLD]
