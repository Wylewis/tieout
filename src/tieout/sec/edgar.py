"""High-level EDGAR API: tickers, filings, XBRL facts, frames and filing documents.

Thin on purpose: it knows SEC URLs and JSON shapes, nothing about periods or tie-outs.
Parsed results are memoized per instance; raw bytes are cached on disk by `SecClient`.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html
from pydantic import BaseModel, ConfigDict

from tieout.errors import NotFoundError
from tieout.sec.client import SecClient
from tieout.sec.models import (
    DATA_API,
    Company,
    CompanyFacts,
    Concept,
    Filing,
    Frame,
    cik10,
    parse_company_concept,
    parse_company_facts,
    parse_filing_table,
    parse_frame,
)

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
SEC_WWW = "https://www.sec.gov"


def normalize_ticker(ticker: str) -> str:
    """SEC writes share classes with a dash: BRK.B and brk/b both become BRK-B."""
    return ticker.strip().upper().replace(".", "-").replace("/", "-")


class CompanyIndex:
    """Ticker ↔ CIK lookups from SEC's company_tickers_exchange.json."""

    def __init__(self, companies: list[Company]) -> None:
        self._by_ticker = {c.ticker: c for c in companies}
        self._by_cik: dict[int, Company] = {}
        for c in companies:  # first listed ticker wins (SEC lists the primary class first)
            self._by_cik.setdefault(c.cik, c)

    def __len__(self) -> int:
        return len(self._by_ticker)

    def resolve(self, ticker_or_cik: str) -> Company:
        key = ticker_or_cik.strip()
        if key.isdigit():
            company = self._by_cik.get(int(key))
        else:
            company = self._by_ticker.get(normalize_ticker(key))
        if company is None:
            msg = f"unknown ticker or CIK: {ticker_or_cik!r}"
            raise NotFoundError(msg, hints=["Use the exchange ticker (e.g. AAPL) or the CIK."])
        return company

    def by_cik(self, cik: int) -> Company | None:
        return self._by_cik.get(cik)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> CompanyIndex:
        fields: list[str] = raw["fields"]
        i_cik, i_name = fields.index("cik"), fields.index("name")
        i_ticker, i_exch = fields.index("ticker"), fields.index("exchange")
        companies = [
            Company(
                cik=int(row[i_cik]),
                ticker=normalize_ticker(str(row[i_ticker])),
                name=str(row[i_name]),
                exchange=row[i_exch] or None,
            )
            for row in raw["data"]
        ]
        return cls(companies)


class Submissions(BaseModel):
    model_config = ConfigDict(frozen=True)

    cik: int
    name: str
    tickers: tuple[str, ...]
    fiscal_year_end: str | None  # "MMDD", e.g. "0928"
    filings: tuple[Filing, ...]  # newest first


class FilingDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    seq: int | None
    description: str
    filename: str
    doc_type: str  # e.g. 10-K, EX-99.1, EX-101.INS
    url: str


class EdgarApi:
    def __init__(self, client: SecClient) -> None:
        self.client = client
        self._index: CompanyIndex | None = None
        self._submissions: dict[int, Submissions] = {}
        self._facts: dict[int, CompanyFacts] = {}

    async def companies(self) -> CompanyIndex:
        if self._index is None:
            self._index = CompanyIndex.from_json(await self.client.get_json(TICKERS_URL))
        return self._index

    async def resolve(self, ticker_or_cik: str) -> Company:
        return (await self.companies()).resolve(ticker_or_cik)

    async def submissions(self, cik: int) -> Submissions:
        """All filings of a company: the `recent` block plus every older page in `files`."""
        if cik in self._submissions:
            return self._submissions[cik]
        raw = await self.client.get_json(f"{DATA_API}/submissions/CIK{cik10(cik)}.json")
        filings = parse_filing_table(cik, raw["filings"]["recent"])
        for page in raw["filings"].get("files", []):
            older = await self.client.get_json(f"{DATA_API}/submissions/{page['name']}")
            filings.extend(parse_filing_table(cik, older))
        filings.sort(key=lambda f: (f.filing_date, f.accession_number), reverse=True)
        result = Submissions(
            cik=cik,
            name=raw["name"],
            tickers=tuple(raw.get("tickers") or ()),
            fiscal_year_end=raw.get("fiscalYearEnd") or None,
            filings=tuple(filings),
        )
        self._submissions[cik] = result
        return result

    async def filing(self, cik: int, accession: str) -> Filing:
        for f in (await self.submissions(cik)).filings:
            if f.accession_number == accession:
                return f
        msg = f"no filing {accession} for CIK {cik}"
        raise NotFoundError(msg, hints=["Get filing ids from search_filings."])

    async def company_facts(self, cik: int) -> CompanyFacts:
        if cik not in self._facts:
            url = f"{DATA_API}/api/xbrl/companyfacts/CIK{cik10(cik)}.json"
            self._facts[cik] = parse_company_facts(await self.client.get_json(url))
        return self._facts[cik]

    async def company_concept(self, cik: int, taxonomy: str, tag: str) -> Concept:
        url = f"{DATA_API}/api/xbrl/companyconcept/CIK{cik10(cik)}/{taxonomy}/{tag}.json"
        return parse_company_concept(await self.client.get_json(url))

    async def frame(self, taxonomy: str, tag: str, unit: str, period: str) -> Frame:
        url = f"{DATA_API}/api/xbrl/frames/{taxonomy}/{tag}/{unit}/{period}.json"
        return parse_frame(await self.client.get_json(url))

    async def filing_documents(self, filing: Filing) -> list[FilingDocument]:
        """Documents in a filing (primary doc, exhibits, XBRL files) from its index page."""
        page = await self.client.get_bytes(filing.index_url)
        return parse_filing_index(page, base_url=filing.index_url)

    async def document(self, url: str) -> bytes:
        return await self.client.get_bytes(url)


def parse_filing_index(page: bytes, *, base_url: str) -> list[FilingDocument]:
    """Parse the 'Document Format Files' table of an EDGAR `-index.htm` page."""
    tree = lxml_html.fromstring(page)
    docs: list[FilingDocument] = []
    for table in tree.xpath('//table[contains(concat(" ", @class, " "), " tableFile ")]'):
        for row in table.xpath(".//tr[td]"):
            cells = row.xpath("./td")
            if len(cells) < 4:
                continue
            links = cells[2].xpath(".//a/@href")
            if not links:
                continue
            href = str(links[0])
            href = href.removeprefix("/ix?doc=")  # inline XBRL viewer wrapper
            seq_text = cells[0].text_content().strip()
            docs.append(
                FilingDocument(
                    seq=int(seq_text) if seq_text.isdigit() else None,
                    description=cells[1].text_content().strip(),
                    filename=href.rsplit("/", 1)[-1],
                    doc_type=cells[3].text_content().strip(),
                    url=urljoin(SEC_WWW, href) if href.startswith("/") else urljoin(base_url, href),
                )
            )
    return docs


def parse_filing_id(filing_id: str) -> tuple[int, str]:
    """'320193:0000320193-25-000079' → (320193, '0000320193-25-000079')."""
    cik_part, sep, accession = filing_id.strip().partition(":")
    if not sep or not cik_part.isdigit() or len(accession.replace("-", "")) != 18:
        msg = (
            f"malformed filing_id {filing_id!r}; "
            "expected 'CIK:ACCESSION' as returned by search_filings"
        )
        raise NotFoundError(msg)
    return int(cik_part), accession


def filing_year(filing: Filing) -> int:
    """Year of the period a filing covers (falls back to the filing date)."""
    reference: date = filing.report_date or filing.filing_date
    return reference.year
