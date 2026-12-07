"""Typed views of SEC's public JSON (submissions, companyfacts, companyconcept, frames).

Numbers are Decimal end to end. Values reach us as exact integers or decimals in JSON, and
binary floats would quietly break a tie-out (0.1 + 0.2 != 0.3).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, computed_field

ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
DATA_API = "https://data.sec.gov"


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


def cik10(cik: int) -> str:
    return f"{cik:010d}"


def accession_nodash(accession: str) -> str:
    return accession.replace("-", "")


class Company(Frozen):
    cik: int
    ticker: str
    name: str
    exchange: str | None = None


class Filing(Frozen):
    """One row of the submissions API."""

    cik: int
    accession_number: str
    form: str
    filing_date: date
    report_date: date | None
    primary_document: str
    primary_doc_description: str | None = None
    items: str | None = None  # 8-K item numbers, e.g. "2.02,9.01"
    is_xbrl: bool = False
    is_inline_xbrl: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def filing_id(self) -> str:
        """Self-contained id: archive paths need the company CIK, not only the accession."""
        return f"{self.cik}:{self.accession_number}"

    @property
    def folder_url(self) -> str:
        return f"{ARCHIVES}/{self.cik}/{accession_nodash(self.accession_number)}"

    @property
    def index_url(self) -> str:
        return f"{self.folder_url}/{self.accession_number}-index.htm"

    @property
    def primary_doc_url(self) -> str:
        return f"{self.folder_url}/{self.primary_document}"


class Fact(Frozen):
    """One reported value of an XBRL concept.

    Careful: `fy`/`fp` describe the *filing* that reported the value, not the period the value
    covers. Apple's FY2017 revenue appears with fy=2019 because the 2019 10-K repeats it.
    The period is `start`..`end` (duration) or `end` alone (instant).
    """

    start: date | None = None
    end: date
    val: Decimal
    accn: str
    fy: int | None = None
    fp: str | None = None
    form: str
    filed: date
    frame: str | None = None

    @property
    def is_instant(self) -> bool:
        return self.start is None

    @property
    def duration_days(self) -> int | None:
        return None if self.start is None else (self.end - self.start).days + 1


class Concept(Frozen):
    """All reported values of one concept for one company, grouped by unit."""

    taxonomy: str
    tag: str
    label: str | None = None
    description: str | None = None
    units: dict[str, tuple[Fact, ...]]

    @property
    def qname(self) -> str:
        return f"{self.taxonomy}:{self.tag}"


class CompanyFacts(Frozen):
    cik: int
    entity_name: str
    concepts: dict[str, Concept]  # keyed by qualified name, e.g. "us-gaap:Revenues"

    def get(self, qname: str) -> Concept | None:
        return self.concepts.get(qname)


class FrameRow(Frozen):
    accn: str
    cik: int
    entity_name: str
    loc: str | None = None
    start: date | None = None
    end: date
    val: Decimal


class Frame(Frozen):
    taxonomy: str
    tag: str
    ccp: str  # calendar period, e.g. CY2024, CY2024Q1, CY2024Q4I
    uom: str
    label: str | None = None
    description: str | None = None
    pts: int
    data: tuple[FrameRow, ...]


# ---------------------------------------------------------------------------------------------
# Parsers from raw JSON. Kept as functions so the raw SEC shape stays visible in one place.
# ---------------------------------------------------------------------------------------------


def _concept(taxonomy: str, tag: str, raw: dict[str, Any]) -> Concept:
    return Concept(
        taxonomy=taxonomy,
        tag=tag,
        label=raw.get("label"),
        description=raw.get("description"),
        units={
            unit: tuple(Fact.model_validate(f) for f in facts)
            for unit, facts in raw.get("units", {}).items()
        },
    )


def parse_company_facts(raw: dict[str, Any]) -> CompanyFacts:
    """`/api/xbrl/companyfacts/CIK##########.json` → CompanyFacts."""
    concepts: dict[str, Concept] = {}
    for taxonomy, tags in raw.get("facts", {}).items():
        for tag, body in tags.items():
            concept = _concept(taxonomy, tag, body)
            concepts[concept.qname] = concept
    return CompanyFacts(cik=int(raw["cik"]), entity_name=raw["entityName"], concepts=concepts)


def parse_company_concept(raw: dict[str, Any]) -> Concept:
    """`/api/xbrl/companyconcept/CIK##########/{taxonomy}/{tag}.json` → Concept."""
    return _concept(raw["taxonomy"], raw["tag"], raw)


def parse_frame(raw: dict[str, Any]) -> Frame:
    """`/api/xbrl/frames/{taxonomy}/{tag}/{unit}/{period}.json` → Frame."""
    return Frame(
        taxonomy=raw["taxonomy"],
        tag=raw["tag"],
        ccp=raw["ccp"],
        uom=raw["uom"],
        label=raw.get("label"),
        description=raw.get("description"),
        pts=int(raw["pts"]),
        data=tuple(
            FrameRow(
                accn=row["accn"],
                cik=int(row["cik"]),
                entity_name=row["entityName"],
                loc=row.get("loc"),
                start=row.get("start"),
                end=row["end"],
                val=row["val"],
            )
            for row in raw["data"]
        ),
    )


def _optional_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def parse_filing_table(cik: int, table: dict[str, list[Any]]) -> list[Filing]:
    """Submissions store filings as parallel column arrays; turn them into rows."""
    n = len(table.get("accessionNumber", []))

    def col(name: str) -> list[Any]:
        values = table.get(name)
        return values if values is not None and len(values) == n else [None] * n

    accession, form, filed = col("accessionNumber"), col("form"), col("filingDate")
    report, primary, description = (
        col("reportDate"),
        col("primaryDocument"),
        col("primaryDocDescription"),
    )
    items, xbrl, ixbrl = col("items"), col("isXBRL"), col("isInlineXBRL")
    return [
        Filing(
            cik=cik,
            accession_number=accession[i],
            form=form[i],
            filing_date=date.fromisoformat(filed[i]),
            report_date=_optional_date(report[i]),
            primary_document=primary[i] or "",
            primary_doc_description=description[i] or None,
            items=items[i] or None,
            is_xbrl=bool(xbrl[i]),
            is_inline_xbrl=bool(ixbrl[i]),
        )
        for i in range(n)
    ]


def concept_url(cik: int, taxonomy: str, tag: str) -> str:
    return f"{DATA_API}/api/xbrl/companyconcept/CIK{cik10(cik)}/{taxonomy}/{tag}.json"
