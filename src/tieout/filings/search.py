"""search_filings: find a company's 10-K, 10-Q and 8-K filings."""

from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel, ConfigDict

from tieout.sec.edgar import EdgarApi, filing_year
from tieout.sec.models import Filing
from tieout.sec.successions import succession_hints

SUPPORTED_FORMS = ("10-K", "10-Q", "8-K")
_FORM_RE = re.compile(r"^\s*(10)[\s-]?([KQ])\s*(/A)?\s*$|^\s*(8)[\s-]?(K)\s*(/A)?\s*$", re.I)


def normalize_form(form: str) -> str:
    """'10k', '10 K', '10-k/a' → '10-K', '10-K/A'. Unknown forms pass through upper-cased."""
    m = _FORM_RE.match(form)
    if not m:
        return form.strip().upper()
    if m.group(1):
        return f"10-{m.group(2).upper()}{(m.group(3) or '').upper()}"
    return f"8-K{(m.group(6) or '').upper()}"


class FilingRef(BaseModel):
    """What the agent needs to pick a filing and cite it."""

    model_config = ConfigDict(frozen=True)

    filing_id: str
    ticker: str
    company: str
    form: str
    filing_date: date
    period_of_report: date | None
    description: str | None
    items: str | None
    primary_doc_url: str
    index_url: str

    @classmethod
    def from_filing(cls, f: Filing, *, ticker: str, company: str) -> FilingRef:
        return cls(
            filing_id=f.filing_id,
            ticker=ticker,
            company=company,
            form=f.form,
            filing_date=f.filing_date,
            period_of_report=f.report_date,
            description=f.primary_doc_description,
            items=f.items,
            primary_doc_url=f.primary_doc_url,
            index_url=f.index_url,
        )


class FilingSearchResult(BaseModel):
    ticker: str
    company: str
    cik: int
    fiscal_year_end: str | None
    query_form: str | None
    query_year: int | None
    filings: list[FilingRef]
    has_more: bool  # more filings match: raise `limit` or narrow by form / year
    hints: list[str] = []


async def search_filings(
    api: EdgarApi,
    ticker: str,
    form: str | None = None,
    year: int | None = None,
    *,
    include_amendments: bool = False,
    limit: int = 20,
) -> FilingSearchResult:
    """Newest-first filings of `ticker`, optionally filtered by form and period year.

    `year` matches the year of the period the filing covers (`reportDate`), so Apple's 10-K for
    the fiscal year ended 2025-09-27 is year 2025 even though it was filed in November.

    Older pages of the filing list are fetched only as needed: reading stops once `limit`
    filings match, and pages filed before `year` are skipped.
    """
    company = await api.resolve(ticker)
    subs = await api.submissions(company.cik)
    # A filing about a period in `year` is filed in `year` or later.
    since = date(year, 1, 1) if year is not None else None
    wanted = normalize_form(form) if form else None

    def keep(f: Filing) -> bool:
        base = f.form.removesuffix("/A")
        if wanted is not None:
            if f.form != wanted and not (include_amendments and base == wanted.removesuffix("/A")):
                return False
        elif base not in SUPPORTED_FORMS or (f.form.endswith("/A") and not include_amendments):
            return False
        return year is None or filing_year(f) == year

    matches: list[Filing] = []
    has_more = False
    async for f in api.iter_filings(company.cik, since=since):
        if not keep(f):
            continue
        if len(matches) == limit:
            has_more = True
            break
        matches.append(f)
    return FilingSearchResult(
        ticker=company.ticker,
        company=subs.name,
        cik=company.cik,
        fiscal_year_end=subs.fiscal_year_end,
        query_form=wanted,
        query_year=year,
        filings=[
            FilingRef.from_filing(f, ticker=company.ticker, company=subs.name) for f in matches
        ],
        has_more=has_more,
        hints=succession_hints(company.cik),
    )
