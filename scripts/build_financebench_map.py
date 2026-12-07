"""Map each FinanceBench 10-K and 10-Q to its EDGAR filing: evals/data/financebench_filings.csv.

Rules, in order:
- 10-K: the company's original 10-K for the fiscal year the document names. FinanceBench names
  fiscal years as companies do: Walmart's 2020 10-K covers the year ended 2020-01-31, Nike's
  2023 10-K the year ended 2023-05-31, and Johnson & Johnson's 2022 10-K the 52-week year ended
  2023-01-01, so a year ending in the first days of January counts for the year before. The
  fiscal year the filing's XBRL declares (dei) is checked against it; a disagreement is noted.
- 10-Q: the 10-Q whose XBRL says it reports that fiscal year and quarter (dei fiscal focus),
  because fiscal quarters do not follow calendar years (Best Buy's Q2 of fiscal 2024 ended
  2023-07-29).

Every row records which rule matched; a document no rule maps keeps an empty filing_id and a note.
Needs SEC_USER_AGENT in .env (SEC responses are cached).

    uv run python scripts/build_financebench_map.py
"""

from __future__ import annotations

from datetime import date, timedelta

import anyio

from tieout.config import get_settings
from tieout.evals.financebench import COMPANY_CIKS, FilingMapping, load, write_mappings
from tieout.filings.search import search_filings
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi

FORMS = {"10k": "10-K", "10q": "10-Q"}
NEW_YEAR_SLACK_DAYS = 10


def fiscal_year_of(period_end: date) -> int:
    """52/53-week years that end in the first days of January belong to the year before
    (Johnson & Johnson's fiscal 2022 ended 2023-01-01); late-January ends keep their year
    (Walmart's fiscal 2020 ended 2020-01-31)."""
    return (period_end - timedelta(days=NEW_YEAR_SLACK_DAYS)).year


async def dei_years(api: EdgarApi, cik: int, accession: str) -> set[int]:
    facts = await api.company_facts(cik)
    return {
        f.fy
        for concept in facts.concepts.values()
        for unit_facts in concept.units.values()
        for f in unit_facts
        if f.accn == accession and f.fy is not None and f.fp == "FY"
    }


async def map_ten_k(api: EdgarApi, base: FilingMapping) -> FilingMapping:
    candidates = []
    for year in (base.doc_period, base.doc_period + 1):
        result = await search_filings(api, str(base.cik), "10-K", year, limit=5)
        candidates += [
            f
            for f in result.filings
            if f.period_of_report and fiscal_year_of(f.period_of_report) == base.doc_period
        ]
    if len(candidates) != 1:
        note = f"{len(candidates)} 10-Ks for fiscal {base.doc_period}"
        return base.model_copy(update={"how": "unmapped", "note": note})
    f = candidates[0]
    accession = f.filing_id.split(":")[1]
    dei = await dei_years(api, base.cik, accession)
    note = "" if not dei or dei == {base.doc_period} else f"dei fiscal years {sorted(dei)}"
    return base.model_copy(
        update={
            "filing_id": f.filing_id,
            "report_date": str(f.period_of_report),
            "filed": str(f.filing_date),
            "how": "10-K fiscal year of period end",
            "note": note,
        }
    )


async def map_ten_q(api: EdgarApi, base: FilingMapping) -> FilingMapping:
    facts = await api.company_facts(base.cik)
    fp = f"Q{base.quarter}"
    accns = {
        f.accn
        for concept in facts.concepts.values()
        for unit_facts in concept.units.values()
        for f in unit_facts
        if f.form == "10-Q" and f.fy == base.doc_period and f.fp == fp
    }
    if len(accns) != 1:
        return base.model_copy(
            update={"how": "unmapped", "note": f"{len(accns)} 10-Qs say FY{base.doc_period} {fp}"}
        )
    filing = await api.filing(base.cik, accns.pop())
    return base.model_copy(
        update={
            "filing_id": filing.filing_id,
            "report_date": str(filing.report_date),
            "filed": str(filing.filing_date),
            "how": "10-Q dei fiscal year and period",
        }
    )


async def main() -> None:
    settings = get_settings()
    items = load(settings.cache_dir)
    docs = {i.doc_name: i for i in items if i.doc_type in FORMS}
    out: list[FilingMapping] = []
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        names: dict[int, str] = {}
        for name, item in sorted(docs.items()):
            cik = COMPANY_CIKS[item.company]
            if cik not in names:
                names[cik] = (await api.submissions(cik)).name
            base = FilingMapping(
                doc_name=name,
                company=item.company,
                cik=cik,
                form=FORMS[item.doc_type],
                doc_period=item.doc_period,
                quarter=item.quarter,
                filing_id=None,
                report_date=None,
                filed=None,
                how="",
            )
            mapped = await (map_ten_q if item.doc_type == "10q" else map_ten_k)(api, base)
            out.append(mapped)
            print(f"{name:32} {names[cik][:28]:28} {mapped.filing_id or '-':32} {mapped.note}")
    write_mappings(out)
    unmapped = sum(m.filing_id is None for m in out)
    print(f"{len(out)} documents, {len(out) - unmapped} mapped, {unmapped} unmapped")


if __name__ == "__main__":
    anyio.run(main)
