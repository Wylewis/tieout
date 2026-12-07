"""Synthetic companyfacts shaped like Apple (FY ends late September) and Walmart (FY ends
January, named after the calendar year in which it ends)."""

from __future__ import annotations

from typing import Any

from tests.helpers import TICKERS, TICKERS_URL, FakeSec, company_facts, fact

AAPL_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
WMT_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000104169.json"

A24 = "0000320193-24-000123"  # 10-K FY2024
A23 = "0000320193-23-000106"  # 10-K FY2023
Q125 = "0000320193-25-000008"  # 10-Q Q1 FY2025
A17 = "0000320193-17-000070"  # 10-K FY2017

FY24 = ("2023-10-01", "2024-09-28")
FY23 = ("2022-09-25", "2023-09-30")
FY22 = ("2021-09-26", "2022-09-24")
FY17 = ("2016-09-25", "2017-09-30")


def k24(start: str, end: str, val: int | str) -> dict[str, Any]:
    return fact(end, val, start=start, accn=A24, fy=2024, fp="FY", filed="2024-11-01")


def k23(start: str, end: str, val: int | str) -> dict[str, Any]:
    return fact(end, val, start=start, accn=A23, fy=2023, fp="FY", filed="2023-11-03")


def q1(start: str | None, end: str, val: int | str) -> dict[str, Any]:
    return fact(end, val, start=start, accn=Q125, fy=2025, fp="Q1", form="10-Q", filed="2025-01-31")


AAPL = company_facts(
    320193,
    "Apple Inc.",
    {
        "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax": {
            "USD": [
                k24(*FY24, 391035000000),
                k24(*FY23, 383285000000),  # as restated in the FY2024 10-K
                k24(*FY22, 394328000000),
                k23(*FY23, 383933000000),  # as originally reported
                k23(*FY22, 394328000000),
                q1("2024-09-29", "2024-12-28", 124300000000),
                q1("2023-10-01", "2023-12-30", 119575000000),
            ]
        },
        "us-gaap:SalesRevenueNet": {
            "USD": [
                fact(FY17[1], 229234000000, start=FY17[0], accn=A17, fy=2017, filed="2017-11-03"),
            ]
        },
        "us-gaap:Assets": {
            "USD": [
                fact("2024-09-28", 364980000000, accn=A24, fy=2024, filed="2024-11-01"),
                fact("2023-09-30", 352583000000, accn=A24, fy=2024, filed="2024-11-01"),
                q1(None, "2024-12-28", 344085000000),
                q1(None, "2024-09-28", 364980000000),
            ]
        },
        "us-gaap:EarningsPerShareDiluted": {"USD/shares": [k24(*FY24, "6.08")]},
        "dei:EntityCommonStockSharesOutstanding": {
            "shares": [fact("2024-10-18", 15115823000, accn=A24, fy=2024, filed="2024-11-01")]
        },
    },
)

WMT_K25 = "0000104169-25-000021"
WMT = company_facts(
    104169,
    "Walmart Inc.",
    {
        "us-gaap:Revenues": {
            "USD": [
                fact(
                    "2025-01-31",
                    680985000000,
                    start="2024-02-01",
                    accn=WMT_K25,
                    fy=2025,
                    filed="2025-03-14",
                ),
                fact(
                    "2024-01-31",
                    648125000000,
                    start="2023-02-01",
                    accn=WMT_K25,
                    fy=2025,
                    filed="2025-03-14",
                ),
            ]
        }
    },
)


def fake_sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    sec.json(AAPL_FACTS_URL, AAPL)
    sec.json(WMT_FACTS_URL, WMT)
    return sec
