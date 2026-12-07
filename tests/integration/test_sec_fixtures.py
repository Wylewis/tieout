"""The tools on real SEC data, offline.

`tests/fixtures/sec` holds responses recorded from SEC by `scripts/build_fixtures.py` (trimmed to
ten companies), in the runtime cache layout. These tests read it with `offline=True`: the same
code path as production, no network. Only scenarios the builder recorded are available; a new
scenario needs a rebuild (a missing response fails with OfflineCacheMissError, never a request).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest

from tieout.config import Settings
from tieout.filings.parse import InlineFact
from tieout.filings.search import search_filings
from tieout.filings.sections import SectionReader
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi, parse_filing_id
from tieout.xbrl.facts import get_xbrl_fact
from tieout.xbrl.frames import get_frame
from tieout.xbrl.periods import parse_period

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"

pytestmark = pytest.mark.anyio


@pytest.fixture
async def api() -> AsyncIterator[EdgarApi]:
    settings = Settings(
        _env_file=None, sec_user_agent="tieout-tests", cache_dir=FIXTURES, offline=True
    )
    async with SecClient(settings) as client:
        yield EdgarApi(client)
        assert client.network_requests == 0


# Each figure is the company's reported, audited value (checked against its 10-K), selected by
# exact fiscal-period dates. Fiscal years follow each company's own naming: Walmart's FY2024
# ends 2024-01-31, Target's FY2024 ends 2025-02-01, NVIDIA's FY2024 ends 2024-01-28.
REPORTED = [
    ("AAPL", "revenue", "FY2024", "391035000000", "2024-09-28"),
    ("AAPL", "net_income", "FY2024", "93736000000", "2024-09-28"),
    ("AAPL", "eps_diluted", "FY2024", "6.08", "2024-09-28"),
    ("AAPL", "total_assets", "FY2023", "352583000000", "2023-09-30"),
    ("MSFT", "revenue", "FY2024", "245122000000", "2024-06-30"),
    ("MSFT", "net_income", "FY2024", "88136000000", "2024-06-30"),
    ("MSFT", "total_assets", "FY2024", "512163000000", "2024-06-30"),
    ("WMT", "revenue", "FY2024", "648125000000", "2024-01-31"),
    ("WMT", "net_income", "FY2024", "15511000000", "2024-01-31"),
    ("TGT", "revenue", "FY2024", "106566000000", "2025-02-01"),
    ("KO", "revenue", "FY2024", "47061000000", "2024-12-31"),
    ("KO", "operating_cash_flow", "FY2024", "6805000000", "2024-12-31"),
    ("JPM", "revenue", "FY2024", "177556000000", "2024-12-31"),
    ("JPM", "total_assets", "FY2024", "4002814000000", "2024-12-31"),
    ("NVDA", "revenue", "FY2024", "60922000000", "2024-01-28"),
    ("JNJ", "net_income", "FY2023", "35153000000", "2023-12-31"),
    ("AMZN", "revenue", "FY2024", "637959000000", "2024-12-31"),
    ("34088", "revenue", "FY2024", "349585000000", "2024-12-31"),  # Exxon Mobil Corp
]


# Older filings do not always name periods the way the company does today: Walmart's say fy=2013
# for its fiscal 2014 (and NVIDIA's likewise until 2015), NVIDIA's 10-Q for the quarter that
# ended 2010-05-02 says fp=Q2, Target's 10-Q for Q3 2022 says fy=2023. Each must still be
# reachable under the name the company's latest 10-K uses.
HISTORIC = [
    ("WMT", "revenue", "FY2014", "476294000000", "2014-01-31"),
    ("WMT", "revenue", "FY2013", "468651000000", "2013-01-31"),
    ("NVDA", "revenue", "FY2014", "4130000000", "2014-01-26"),
    ("NVDA", "revenue", "Q1 FY2011", "1001813000", "2010-05-02"),
    ("NVDA", "revenue", "Q2 FY2011", "811208000", "2010-08-01"),
    ("TGT", "revenue", "Q3 FY2022", "26518000000", "2022-10-29"),
]


@pytest.mark.parametrize("case", REPORTED, ids=lambda c: "-".join(c[:3]))
async def test_reported_values(api: EdgarApi, case: tuple[str, str, str, str, str]) -> None:
    ticker, metric, period, value, end = case
    result = await get_xbrl_fact(api, ticker, metric, period)
    assert result.found, result.hints
    assert result.value == Decimal(value)
    assert result.period_end is not None
    assert result.period_end.isoformat() == end
    assert result.form == "10-K"


@pytest.mark.parametrize("case", HISTORIC, ids=lambda c: "-".join(c[:3]))
async def test_old_periods_go_by_the_latest_10k_naming(
    api: EdgarApi, case: tuple[str, str, str, str, str]
) -> None:
    ticker, metric, period, value, end = case
    result = await get_xbrl_fact(api, ticker, metric, period)
    assert result.found, result.hints
    assert (result.value, str(result.period_end)) == (Decimal(value), end)
    asked = parse_period(period)
    assert result.fiscal_year == asked.fiscal_year
    assert result.fiscal_period == (f"Q{asked.quarter}" if asked.quarter else "FY")


async def test_statement_value_beats_rounded_proxy_value(api: EdgarApi) -> None:
    """JPMorgan's 2025 proxy repeats FY2024 net income as 58,500,000,000; the 10-K says
    58,471,000,000. The frames API returns the proxy's figure; get_xbrl_fact must not."""
    fact = await get_xbrl_fact(api, "JPM", "net_income", "FY2024")
    assert fact.value == Decimal(58_471_000_000)
    assert fact.form == "10-K"

    frame = await get_frame(api, "net_income", "CY2024", tickers=["JPM"])
    assert [r.value for r in frame.rows] == [Decimal(58_500_000_000)]
    assert any("confirm a figure with get_xbrl_fact" in h for h in frame.hints)


@pytest.mark.parametrize(
    ("ticker", "period", "latest", "original"),
    [
        ("NVDA", "FY2024", "1.19", "11.93"),  # 10-for-1 split, June 2024
        ("WMT", "FY2023", "1.42", "4.27"),  # 3-for-1 split, February 2024
    ],
)
async def test_split_adjusted_eps_keeps_the_original(
    api: EdgarApi, ticker: str, period: str, latest: str, original: str
) -> None:
    result = await get_xbrl_fact(api, ticker, "eps_diluted", period)
    assert result.value == Decimal(latest)
    assert result.selection is not None
    assert "restated" in result.selection
    assert Decimal(original) in [a.value for a in result.alternatives]
    first = await get_xbrl_fact(api, ticker, "eps_diluted", period, policy="original")
    assert first.value == Decimal(original)


async def test_successor_registrant_points_to_its_predecessor(api: EdgarApi) -> None:
    miss = await get_xbrl_fact(api, "XOM", "revenue", "FY2024")
    assert not miss.found
    assert miss.cik == 2115436
    assert any("pass 34088 instead of the ticker" in h for h in miss.hints)


def _consistent(fact: InlineFact, reported: set[Decimal]) -> bool:
    """Equal to SEC's value at the precision the filing declares for this fact (`decimals`)."""
    assert fact.value is not None
    if fact.decimals in (None, "INF"):
        return fact.value in reported
    half_unit = Decimal(5) * Decimal(10) ** (-int(fact.decimals) - 1)
    return any(abs(fact.value - r) <= half_unit for r in reported)


@pytest.mark.parametrize(
    ("ticker", "form"),
    [("AAPL", "10-K"), ("AAPL", "10-Q"), ("MSFT", "10-Q"), ("KO", "10-K"), ("WMT", "10-K")],
)
async def test_parsed_facts_agree_with_sec(api: EdgarApi, ticker: str, form: str) -> None:
    """Two independent paths to the same numbers: our parser reading the filing's inline XBRL
    (scale, sign, formats) and SEC's companyfacts API. Every value we can pair must agree."""
    ref = (await search_filings(api, ticker, form, limit=1)).filings[0]
    cik, accession = parse_filing_id(ref.filing_id)
    doc = await SectionReader(api).document(await api.filing(cik, accession))
    facts = await api.company_facts(cik)

    checked, disagree = 0, []
    for fact in doc.facts:
        concept = facts.get(fact.concept)
        if fact.dimensions or fact.value is None or concept is None:
            continue
        reported = {
            f.val
            for unit_facts in concept.units.values()
            for f in unit_facts
            if f.accn == accession and f.start == fact.period_start and f.end == fact.period_end
        }
        if not reported:
            continue
        checked += 1
        if not _consistent(fact, reported):
            disagree.append((fact.concept, fact.period_end, fact.value, reported))
    assert disagree == []
    assert checked >= 80  # the trimmed companyfacts keep ~30 concepts per company


async def test_sections_of_real_filings(api: EdgarApi) -> None:
    reader = SectionReader(api)
    k = (await search_filings(api, "AAPL", "10-K", limit=1)).filings[0]
    mda = await reader.get_section(k.filing_id, "MD&A")
    assert mda.item == "7"
    assert mda.title.startswith("Management")
    assert "net sales" in mda.text.lower()
    assert mda.available_items == [
        *("1", "1A", "1B", "1C", "2", "3", "4", "5", "6", "7", "7A", "8"),
        *("9", "9A", "9B", "9C", "10", "11", "12", "13", "14", "15", "16"),
    ]
    statements = await reader.get_section(k.filing_id, "Item 8")
    assert len(statements.table_ids) >= 10

    wmt = (await search_filings(api, "WMT", "10-K", limit=1)).filings[0]
    cyber = await reader.get_section(wmt.filing_id, "1C")
    assert cyber.title == "CYBERSECURITY"  # "ITEM 1C." and the title sit in separate cells

    q = (await search_filings(api, "MSFT", "10-Q", limit=1)).filings[0]
    first = await reader.get_section(q.filing_id, "MD&A")
    assert first.item == "I-2"
    assert first.total_pages >= 2
    second = await reader.get_section(q.filing_id, "MD&A", page=2)
    assert second.text not in first.text


async def test_earnings_release(api: EdgarApi) -> None:
    eight_ks = await search_filings(api, "AAPL", "8-K", limit=40)
    earnings = next(f for f in eight_ks.filings if f.items and "2.02" in f.items)
    reader = SectionReader(api)
    item = await reader.get_section(earnings.filing_id, "2.02")
    assert item.item == "2.02"
    release = await reader.get_section(earnings.filing_id, "EX-99.1")
    assert "net sales" in release.text.lower()
    assert release.table_ids


async def test_frame_across_companies(api: EdgarApi) -> None:
    frame = await get_frame(api, "revenue", "CY2024", tickers=["AAPL", "MSFT", "AMZN"])
    assert {r.ticker for r in frame.rows} == {"AAPL", "MSFT", "AMZN"}
    assert frame.rows[0].ticker == "AMZN"  # sorted by value


async def test_search_on_a_prolific_filer(api: EdgarApi) -> None:
    """JPMorgan files thousands of documents a year; a search reads only what it needs."""
    result = await search_filings(api, "JPM")
    assert len(result.filings) == 20
    assert result.has_more
    assert {f.form.removesuffix("/A") for f in result.filings} <= {"10-K", "10-Q", "8-K"}
