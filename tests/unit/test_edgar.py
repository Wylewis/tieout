from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import TICKERS, TICKERS_URL, FakeSec, submissions
from tieout.errors import NotFoundError
from tieout.sec.edgar import (
    CompanyIndex,
    normalize_ticker,
    parse_filing_id,
    parse_filing_index,
)

SUBS_URL = "https://data.sec.gov/submissions/CIK0000320193.json"
OLDER_URL = "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"
K25 = "0000320193-25-000079"
Q25 = "0000320193-25-000073"
K09 = "0001193125-09-214859"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("aapl", "AAPL"), (" brk.b ", "BRK-B"), ("brk/a", "BRK-A"), ("BF-B", "BF-B")],
)
def test_normalize_ticker(raw: str, expected: str) -> None:
    assert normalize_ticker(raw) == expected


def test_company_index_resolves_tickers_and_ciks() -> None:
    index = CompanyIndex.from_json(TICKERS)
    assert len(index) == 4
    assert index.resolve("aapl").cik == 320193
    assert index.resolve("BRK.B").ticker == "BRK-B"
    # A CIK maps to the first listed share class.
    assert index.resolve("1067983").ticker == "BRK-B"
    assert index.resolve("0000320193").ticker == "AAPL"
    company = index.by_cik(104169)
    assert company is not None
    assert company.exchange == "NYSE"
    assert index.by_cik(1) is None


def test_company_index_unknown_ticker_has_hint() -> None:
    index = CompanyIndex.from_json(TICKERS)
    with pytest.raises(NotFoundError) as err:
        index.resolve("ZZZZ")
    assert err.value.hints


def test_parse_filing_id() -> None:
    assert parse_filing_id(f"320193:{K25}") == (320193, K25)
    for bad in ["", K25, "apple:" + K25, "320193:0000320193-25"]:
        with pytest.raises(NotFoundError):
            parse_filing_id(bad)


INDEX_PAGE = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
  <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
  <tr><td>1</td><td>10-K</td>
      <td><a href="/ix?doc=/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm">
      aapl-20250927.htm</a></td><td>10-K</td><td>1 MB</td></tr>
  <tr><td>2</td><td>EXHIBIT 99.1</td><td><a href="ex991.htm">ex991.htm</a></td>
      <td>EX-99.1</td><td>9 KB</td></tr>
  <tr><td>&nbsp;</td><td>Complete submission text file</td><td></td><td></td><td>9 MB</td></tr>
  <tr><td>short</td></tr>
</table>
<table class="tableFile" summary="Data Files">
  <tr><td>6</td><td>XBRL INSTANCE</td><td><a href="aapl_htm.xml">aapl_htm.xml</a></td>
      <td>EX-101.INS</td><td>4 MB</td></tr>
</table>
</body></html>"""


def test_parse_filing_index() -> None:
    base = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/x-index.htm"
    docs = parse_filing_index(INDEX_PAGE, base_url=base)
    assert [d.doc_type for d in docs] == ["10-K", "EX-99.1", "EX-101.INS"]
    primary, exhibit, instance = docs
    assert primary.seq == 1
    assert primary.filename == "aapl-20250927.htm"
    assert primary.url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"
    )
    assert exhibit.url.endswith("/000032019325000079/ex991.htm")
    assert exhibit.description == "EXHIBIT 99.1"
    assert instance.seq == 6


def _sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    sec.json(
        SUBS_URL,
        submissions(
            320193,
            "Apple Inc.",
            [
                (Q25, "10-Q", "2025-08-01", "2025-06-28", "aapl-20250628.htm"),
                (K25, "10-K", "2025-10-31", "2025-09-27", "aapl-20250927.htm"),
            ],
            files=["CIK0000320193-submissions-001.json"],
        ),
    )
    sec.json(
        OLDER_URL,
        {
            "accessionNumber": [K09],
            "form": ["10-K"],
            "filingDate": ["2009-10-27"],
            "reportDate": ["2009-09-26"],
            "primaryDocument": ["d10k.htm"],
        },
    )
    return sec


@pytest.mark.anyio
async def test_submissions_paginates_and_sorts(tmp_path: Path) -> None:
    sec = _sec()
    api = sec.api(tmp_path)
    subs = await api.submissions(320193)
    assert subs.name == "Apple Inc."
    assert subs.tickers == ("AAPL",)
    assert subs.fiscal_year_end == "0928"
    assert [f.accession_number for f in subs.filings] == [K25, Q25, K09]
    old = subs.filings[-1]
    assert old.primary_doc_description is None  # column absent in the older page
    assert old.primary_doc_url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000119312509214859/d10k.htm"
    )
    assert subs.filings[0].filing_id == f"320193:{K25}"
    assert subs.filings[0].index_url.endswith(f"/000032019325000079/{K25}-index.htm")

    # Memoized: no second round of requests.
    before = len(sec.requests)
    assert await api.submissions(320193) is subs
    assert len(sec.requests) == before


@pytest.mark.anyio
async def test_filing_lookup(tmp_path: Path) -> None:
    api = _sec().api(tmp_path)
    filing = await api.filing(320193, K25)
    assert filing.form == "10-K"
    with pytest.raises(NotFoundError):
        await api.filing(320193, "0000320193-99-000001")


@pytest.mark.anyio
async def test_resolve_and_documents(tmp_path: Path) -> None:
    sec = _sec()
    api = sec.api(tmp_path)
    assert (await api.resolve("aapl")).cik == 320193
    filing = await api.filing(320193, K25)
    sec.bytes(filing.index_url, INDEX_PAGE)
    docs = await api.filing_documents(filing)
    assert len(docs) == 3
    sec.bytes(docs[0].url, b"<html>doc</html>")
    assert await api.document(docs[0].url) == b"<html>doc</html>"


@pytest.mark.anyio
async def test_company_concept_and_frame(tmp_path: Path) -> None:
    sec = FakeSec()
    sec.json(
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Assets.json",
        {
            "cik": 320193,
            "taxonomy": "us-gaap",
            "tag": "Assets",
            "label": "Assets",
            "description": "Total assets",
            "entityName": "Apple Inc.",
            "units": {
                "USD": [
                    {
                        "end": "2025-09-27",
                        "val": 359241000000,
                        "accn": K25,
                        "fy": 2025,
                        "fp": "FY",
                        "form": "10-K",
                        "filed": "2025-10-31",
                    }
                ]
            },
        },
    )
    sec.json(
        "https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/CY2024Q4I.json",
        {
            "taxonomy": "us-gaap",
            "tag": "Assets",
            "ccp": "CY2024Q4I",
            "uom": "USD",
            "pts": 1,
            "data": [
                {
                    "accn": K25,
                    "cik": 320193,
                    "entityName": "Apple Inc.",
                    "end": "2024-12-28",
                    "val": 344085000000,
                }
            ],
        },
    )
    api = sec.api(tmp_path)
    concept = await api.company_concept(320193, "us-gaap", "Assets")
    assert concept.qname == "us-gaap:Assets"
    assert concept.units["USD"][0].is_instant
    frame = await api.frame("us-gaap", "Assets", "USD", "CY2024Q4I")
    assert frame.pts == 1
    assert frame.data[0].start is None
