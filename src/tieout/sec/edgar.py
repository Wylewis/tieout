"""High-level EDGAR API: tickers, filings, XBRL facts, frames and filing documents.

Thin on purpose: it knows SEC URLs and JSON shapes, nothing about periods or tie-outs.
Parsed results are memoized per instance; raw bytes are cached on disk by `SecClient`.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html
from pydantic import BaseModel, ConfigDict

from tieout.errors import NotFoundError, SecNotFoundError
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


class SubmissionsPage(BaseModel):
    """An older page of a company's filing list, as `filings.files` describes it."""

    model_config = ConfigDict(frozen=True)

    name: str
    filing_from: date | None
    filing_to: date | None

    def overlaps(self, start: date, end: date) -> bool:
        if self.filing_from is None or self.filing_to is None:
            return True
        return self.filing_from <= end and self.filing_to >= start


class Submissions(BaseModel):
    """A company's header and its `recent` filings; older pages are listed, not loaded."""

    model_config = ConfigDict(frozen=True)

    cik: int
    name: str
    tickers: tuple[str, ...]
    fiscal_year_end: str | None  # "MMDD", e.g. "0928"
    filings: tuple[Filing, ...]  # the `recent` block, newest first
    older_pages: tuple[SubmissionsPage, ...]  # newest first


def _page(entry: dict[str, Any]) -> SubmissionsPage:
    def day(key: str) -> date | None:
        value = entry.get(key)
        return date.fromisoformat(value) if value else None

    return SubmissionsPage(
        name=entry["name"], filing_from=day("filingFrom"), filing_to=day("filingTo")
    )


def _newest_first(filings: list[Filing]) -> tuple[Filing, ...]:
    return tuple(sorted(filings, key=lambda f: (f.filing_date, f.accession_number), reverse=True))


_ACCESSION_YEAR_RE = re.compile(r"^\d{10}-(\d{2})-\d{6}$")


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
        self._pages: dict[str, tuple[Filing, ...]] = {}
        self._facts: dict[int, CompanyFacts] = {}

    async def companies(self) -> CompanyIndex:
        if self._index is None:
            self._index = CompanyIndex.from_json(await self.client.get_json(TICKERS_URL))
        return self._index

    async def resolve(self, ticker_or_cik: str) -> Company:
        """A listed ticker, or any CIK: delisted and predecessor registrants have no ticker but
        their filings stay on EDGAR."""
        key = ticker_or_cik.strip().upper().removeprefix("CIK")
        index = await self.companies()
        if not key.isdigit():
            return index.resolve(ticker_or_cik)
        listed = index.by_cik(int(key))
        if listed is not None:
            return listed
        try:
            subs = await self.submissions(int(key))
        except SecNotFoundError:
            msg = f"unknown CIK: {ticker_or_cik!r}"
            raise NotFoundError(msg, hints=["Check the CIK on EDGAR company search."]) from None
        ticker = subs.tickers[0] if subs.tickers else f"CIK{subs.cik}"
        return Company(cik=subs.cik, ticker=normalize_ticker(ticker), name=subs.name)

    async def submissions(self, cik: int) -> Submissions:
        """A company's header, its `recent` filings and the list of older pages (one request).

        Prolific filers (banks issuing structured notes) have dozens of older pages, so they are
        fetched only when a lookup reaches them: see `iter_filings` and `filing`.
        """
        if cik in self._submissions:
            return self._submissions[cik]
        raw = await self.client.get_json(f"{DATA_API}/submissions/CIK{cik10(cik)}.json")
        pages = [_page(entry) for entry in raw["filings"].get("files", [])]
        pages.sort(key=lambda p: p.filing_to or date.max, reverse=True)
        result = Submissions(
            cik=cik,
            name=raw["name"],
            tickers=tuple(raw.get("tickers") or ()),
            fiscal_year_end=raw.get("fiscalYearEnd") or None,
            filings=_newest_first(parse_filing_table(cik, raw["filings"]["recent"])),
            older_pages=tuple(pages),
        )
        self._submissions[cik] = result
        return result

    async def older_filings(self, cik: int, page: SubmissionsPage) -> tuple[Filing, ...]:
        if page.name not in self._pages:
            raw = await self.client.get_json(f"{DATA_API}/submissions/{page.name}")
            self._pages[page.name] = _newest_first(parse_filing_table(cik, raw))
        return self._pages[page.name]

    async def iter_filings(self, cik: int, *, since: date | None = None) -> AsyncIterator[Filing]:
        """Filings newest first. Older pages are fetched only when iteration reaches them, and
        pages that end before `since` are never fetched (their filings are not yielded)."""
        subs = await self.submissions(cik)
        for filing in subs.filings:
            yield filing
        for page in subs.older_pages:
            if since is not None and page.filing_to is not None and page.filing_to < since:
                return
            for filing in await self.older_filings(cik, page):
                yield filing

    async def filing(self, cik: int, accession: str) -> Filing:
        subs = await self.submissions(cik)
        pages = list(subs.older_pages)
        m = _ACCESSION_YEAR_RE.match(accession)
        if m:  # the accession's middle part is the year it was assigned: try those pages first
            yy = int(m.group(1))
            year = 1900 + yy if yy >= 90 else 2000 + yy  # EDGAR accessions start in 1993
            start, end = date(year, 1, 1), date(year + 1, 1, 31)
            pages.sort(key=lambda p: not p.overlaps(start, end))
        for filing in subs.filings:
            if filing.accession_number == accession:
                return filing
        for page in pages:
            for filing in await self.older_filings(cik, page):
                if filing.accession_number == accession:
                    return filing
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
