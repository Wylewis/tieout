from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import TICKERS, TICKERS_URL, FakeSec, submissions
from tieout.errors import NotFoundError
from tieout.filings.search import normalize_form, search_filings

SUBS_URL = "https://data.sec.gov/submissions/CIK0000320193.json"
ROWS: list[tuple[str, str, str, str | None, str]] = [
    ("0000320193-25-000080", "8-K", "2025-10-30", "2025-10-30", "ex.htm"),
    ("0000320193-25-000079", "10-K", "2025-10-31", "2025-09-27", "k25.htm"),
    ("0000320193-25-000073", "10-Q", "2025-08-01", "2025-06-28", "q3.htm"),
    ("0000320193-25-000070", "4", "2025-07-15", None, "form4.xml"),
    ("0000320193-25-000060", "10-K/A", "2025-03-01", "2024-09-28", "ka.htm"),
    ("0000320193-24-000123", "10-K", "2024-11-01", "2024-09-28", "k24.htm"),
    ("0000320193-24-000081", "10-Q", "2024-08-02", "2024-06-29", "q24.htm"),
]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10-K", "10-K"),
        ("10k", "10-K"),
        (" 10 q ", "10-Q"),
        ("10-k/a", "10-K/A"),
        ("8k", "8-K"),
        ("8-K/A", "8-K/A"),
        ("s-8", "S-8"),
    ],
)
def test_normalize_form(raw: str, expected: str) -> None:
    assert normalize_form(raw) == expected


def _sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    sec.json(SUBS_URL, submissions(320193, "Apple Inc.", ROWS))
    return sec


@pytest.mark.anyio
async def test_default_lists_supported_forms_without_amendments(tmp_path: Path) -> None:
    result = await search_filings(_sec().api(tmp_path), "aapl")
    assert result.company == "Apple Inc."
    assert result.cik == 320193
    assert [f.form for f in result.filings] == ["10-K", "8-K", "10-Q", "10-K", "10-Q"]
    assert not result.has_more
    k = result.filings[0]
    assert k.filing_id == "320193:0000320193-25-000079"
    assert k.primary_doc_url.endswith("/000032019325000079/k25.htm")
    eight_k = result.filings[1]
    assert eight_k.items == "2.02,9.01"


@pytest.mark.anyio
async def test_form_and_year_filters(tmp_path: Path) -> None:
    api = _sec().api(tmp_path)
    tens = await search_filings(api, "AAPL", form="10k")
    assert tens.query_form == "10-K"
    assert [f.filing_id.split(":")[1] for f in tens.filings] == [
        "0000320193-25-000079",
        "0000320193-24-000123",
    ]
    # Year is the year of the period covered, not of the filing date.
    fy24 = await search_filings(api, "AAPL", form="10-K", year=2024)
    assert [f.period_of_report.isoformat() for f in fy24.filings if f.period_of_report] == [
        "2024-09-28"
    ]
    with_amendments = await search_filings(api, "AAPL", form="10-K", include_amendments=True)
    assert [f.form for f in with_amendments.filings] == ["10-K", "10-K/A", "10-K"]
    only_amendments = await search_filings(api, "AAPL", form="10-K/A")
    assert [f.form for f in only_amendments.filings] == ["10-K/A"]
    other = await search_filings(api, "AAPL", form="4")
    assert len(other.filings) == 1


@pytest.mark.anyio
async def test_limit_reports_more(tmp_path: Path) -> None:
    result = await search_filings(_sec().api(tmp_path), "AAPL", limit=2)
    assert len(result.filings) == 2
    assert result.has_more
    exact = await search_filings(_sec().api(tmp_path), "AAPL", limit=5)
    assert not exact.has_more


@pytest.mark.anyio
async def test_unknown_ticker(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        await search_filings(_sec().api(tmp_path), "NOPE")
