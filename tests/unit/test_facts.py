from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from tests.helpers import company_facts, fact
from tests.unit.xbrl_data import A23, A24, AAPL_FACTS_URL, Q125, fake_sec
from tieout.errors import NotFoundError
from tieout.xbrl.concepts import resolve_concepts
from tieout.xbrl.facts import get_xbrl_fact, normalize_unit


@pytest.mark.anyio
async def test_annual_value_with_provenance(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    r = await get_xbrl_fact(api, "aapl", "revenue", "FY2024")
    assert r.found
    assert r.value == Decimal(391035000000)
    assert r.concept == "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
    assert (r.fiscal_year, r.fiscal_period, r.unit) == (2024, "FY", "USD")
    assert r.accn == A24
    assert r.filing_id == f"320193:{A24}"
    assert r.source_url == (
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/"
        "RevenueFromContractWithCustomerExcludingAssessedTax.json"
    )
    assert r.filing_url is not None
    assert r.filing_url.endswith(f"/000032019324000123/{A24}-index.htm")


@pytest.mark.anyio
async def test_restated_value_latest_vs_original(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    latest = await get_xbrl_fact(api, "AAPL", "revenue", "FY2023")
    assert latest.value == Decimal(383285000000)
    assert latest.selection is not None
    assert "restated" in latest.selection
    assert [a.value for a in latest.alternatives] == [Decimal(383933000000)]
    original = await get_xbrl_fact(api, "AAPL", "revenue", "FY2023", policy="original")
    assert original.value == Decimal(383933000000)
    pinned = await get_xbrl_fact(api, "AAPL", "revenue", "FY2023", filing_id=f"320193:{A23}")
    assert pinned.value == Decimal(383933000000)


@pytest.mark.anyio
async def test_alias_falls_back_to_older_concept(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    r = await get_xbrl_fact(api, "AAPL", "net sales", "FY2017")
    assert r.found
    assert r.concept == "us-gaap:SalesRevenueNet"
    assert r.value == Decimal(229234000000)


def test_a_metric_names_one_quantity() -> None:
    assert resolve_concepts("cash")[0] == ["us-gaap:CashAndCashEquivalentsAtCarryingValue"]
    assert resolve_concepts("cash and equivalents") == resolve_concepts("cash")
    assert resolve_concepts("cash including restricted cash")[0] == [
        "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
    ]
    revenue, _ = resolve_concepts("revenue")
    total = revenue.index("us-gaap:RegulatedAndUnregulatedOperatingRevenue")
    assert total < revenue.index("us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax")


@pytest.mark.anyio
async def test_a_utility_reports_revenue_as_total_operating_revenues(tmp_path: Path) -> None:
    """Duke Energy: total operating revenues beat the narrower contract revenue."""
    sec = fake_sec()
    sec.json(
        AAPL_FACTS_URL,
        company_facts(
            320193,
            "Apple Inc.",
            {
                "us-gaap:RegulatedAndUnregulatedOperatingRevenue": {
                    "USD": [fact("2024-09-28", 32_237, start="2023-10-01", accn=A24)]
                },
                "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax": {
                    "USD": [fact("2024-09-28", 31_741, start="2023-10-01", accn=A24)]
                },
            },
        ),
    )
    r = await get_xbrl_fact(sec.api(tmp_path), "AAPL", "revenue", "FY2024")
    assert (r.concept, r.value) == (
        "us-gaap:RegulatedAndUnregulatedOperatingRevenue",
        Decimal(32_237),
    )


@pytest.mark.anyio
async def test_quarter_and_instant(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    q = await get_xbrl_fact(api, "AAPL", "revenue", "Q1 2025")
    assert (q.value, q.accn, q.fiscal_period) == (Decimal(124300000000), Q125, "Q1")
    assets = await get_xbrl_fact(api, "AAPL", "total assets", "FY2024")
    assert assets.value == Decimal(364980000000)
    assert assets.period_start is None
    at_date = await get_xbrl_fact(api, "AAPL", "us-gaap:Assets", "2024-12-28")
    assert at_date.value == Decimal(344085000000)
    rng = await get_xbrl_fact(api, "AAPL", "revenue", "2023-10-01..2024-09-28")
    assert rng.value == Decimal(391035000000)


@pytest.mark.anyio
async def test_per_share_unit(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    r = await get_xbrl_fact(api, "AAPL", "diluted eps", "FY2024")
    assert (r.value, r.unit) == (Decimal("6.08"), "USD/shares")
    assert normalize_unit("USD-per-shares") == "USD/shares"


@pytest.mark.anyio
async def test_misses_explain_themselves(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    q4 = await get_xbrl_fact(api, "AAPL", "revenue", "Q4 2024")
    assert not q4.found
    assert any("9-month" in h for h in q4.hints)
    future = await get_xbrl_fact(api, "AAPL", "revenue", "FY2030")
    assert not future.found
    assert any("FY2022 to FY2024" in h for h in future.hints)
    absent = await get_xbrl_fact(api, "AAPL", "inventory", "FY2024")
    assert not absent.found
    assert absent.message is not None
    assert "InventoryNet" in absent.message
    pinned = await get_xbrl_fact(api, "AAPL", "revenue", "FY2024", filing_id=f"320193:{A23}")
    assert not pinned.found
    assert any("filing_id" in h for h in pinned.hints)


@pytest.mark.anyio
async def test_similar_concept_hints(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    r = await get_xbrl_fact(api, "AAPL", "us-gaap:RevenueFromSomethingElse", "FY2024")
    assert not r.found
    assert r.hints
    assert "RevenueFromContractWithCustomerExcludingAssessedTax" in r.hints[0]


@pytest.mark.anyio
async def test_bad_inputs_raise(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    with pytest.raises(NotFoundError):
        await get_xbrl_fact(api, "NOPE", "revenue", "FY2024")
    with pytest.raises(ValueError, match="unrecognized period"):
        await get_xbrl_fact(api, "AAPL", "revenue", "last year")
    with pytest.raises(ValueError, match="unrecognized concept"):
        await get_xbrl_fact(api, "AAPL", "revenue growth %", "FY2024")


@pytest.mark.anyio
async def test_walmart_fiscal_year(tmp_path: Path) -> None:
    api = fake_sec().api(tmp_path)
    r = await get_xbrl_fact(api, "WMT", "revenue", "FY2025")
    assert r.value == Decimal(680985000000)
    assert str(r.period_end) == "2025-01-31"


@pytest.mark.anyio
async def test_statement_values_beat_later_proxy_values(tmp_path: Path) -> None:
    """A proxy's pay-versus-performance XBRL repeats net income rounded, and is filed after the
    10-K: "latest" must still return the 10-K's figure."""
    k24 = "0000320193-25-000010"
    proxy = "0001193125-25-070001"
    sec = fake_sec()
    sec.json(
        AAPL_FACTS_URL,
        company_facts(
            320193,
            "Apple Inc.",
            {
                "us-gaap:NetIncomeLoss": {
                    "USD": [
                        fact(
                            "2024-12-31",
                            58_471_000_000,
                            start="2024-01-01",
                            accn=k24,
                            filed="2025-02-14",
                        ),
                        fact(
                            "2024-12-31",
                            58_500_000_000,
                            start="2024-01-01",
                            accn=proxy,
                            form="DEF 14A",
                            filed="2025-04-07",
                        ),
                        # Only the proxy reports this year (it covers five years of pay).
                        fact(
                            "2020-12-31",
                            29_100_000_000,
                            start="2020-01-01",
                            accn=proxy,
                            fy=2024,
                            form="DEF 14A",
                            filed="2025-04-07",
                        ),
                    ]
                }
            },
        ),
    )
    api = sec.api(tmp_path)
    result = await get_xbrl_fact(api, "AAPL", "net_income", "FY2024")
    assert result.value == Decimal(58_471_000_000)
    assert result.form == "10-K"
    assert result.alternatives == []
    fallback = await get_xbrl_fact(api, "AAPL", "net_income", "2020-01-01..2020-12-31")
    assert fallback.value == Decimal(29_100_000_000)
    assert fallback.form == "DEF 14A"
