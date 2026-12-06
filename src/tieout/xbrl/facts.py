"""get_xbrl_fact: the value a company reported for a concept and period, with its provenance."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from tieout.sec.edgar import EdgarApi, parse_filing_id
from tieout.sec.models import Concept, Fact, concept_url
from tieout.sec.successions import succession_hints
from tieout.xbrl.concepts import resolve_concepts, similar_concepts
from tieout.xbrl.periods import (
    ANNUAL_DAYS,
    QUARTER_DAYS,
    FiscalCalendar,
    PeriodKind,
    PeriodQuery,
    parse_period,
)

SelectionPolicy = Literal["latest", "original"]
UNIT_PREFERENCE = ("USD", "USD/shares", "shares", "pure")


def normalize_unit(unit: str) -> str:
    """Frames spell per-share units 'USD-per-shares'; companyfacts uses 'USD/shares'."""
    return unit.strip().replace("-per-", "/")


class ReportedValue(BaseModel):
    concept: str
    unit: str
    value: Decimal
    start: date | None
    end: date
    accn: str
    form: str
    filed: date

    @classmethod
    def of(cls, concept: str, unit: str, f: Fact) -> ReportedValue:
        return cls(
            concept=concept,
            unit=unit,
            value=f.val,
            start=f.start,
            end=f.end,
            accn=f.accn,
            form=f.form,
            filed=f.filed,
        )


class XbrlFactResult(BaseModel):
    """Either a found value with full provenance, or a miss with hints the agent can act on."""

    found: bool
    ticker: str
    cik: int
    entity_name: str
    requested_concept: str
    requested_period: str
    concept: str | None = None
    label: str | None = None
    unit: str | None = None
    value: Decimal | None = None
    period_start: date | None = None
    period_end: date | None = None
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    accn: str | None = None
    form: str | None = None
    filed: date | None = None
    filing_id: str | None = None
    source_url: str | None = None
    filing_url: str | None = None
    selection: str | None = None
    alternatives: list[ReportedValue] = []
    message: str | None = None
    hints: list[str] = []


def is_instant_concept(concept: Concept) -> bool:
    facts = [f for unit_facts in concept.units.values() for f in unit_facts]
    return sum(f.is_instant for f in facts) * 2 > len(facts)


def pick_unit(concept: Concept, requested: str | None, default: str | None) -> str | None:
    units = list(concept.units)
    for candidate in (requested, default, *UNIT_PREFERENCE):
        if candidate and normalize_unit(candidate) in concept.units:
            return normalize_unit(candidate)
    return units[0] if units else None


def _reference_end(q: PeriodQuery, cal: FiscalCalendar) -> date | None:
    """End date of the fiscal period a query names, from the company's own calendar."""
    if q.fiscal_year is None:
        return None
    if q.kind is PeriodKind.FISCAL_YEAR or q.quarter == 4:
        ref = cal.get(q.fiscal_year, "FY")
    else:
        ref = cal.get(q.fiscal_year, f"Q{q.quarter}")
    return ref.end if ref else None


def matches(f: Fact, q: PeriodQuery, cal: FiscalCalendar, *, instant: bool) -> bool:
    """Does fact `f` cover exactly the requested period?"""
    if instant != f.is_instant:
        return False
    if q.kind is PeriodKind.RANGE:
        return f.start == q.start and f.end == q.end
    if q.kind is PeriodKind.INSTANT:
        return f.end == q.end
    end = _reference_end(q, cal)
    if end is None or f.end != end:
        return False
    if instant:
        return True
    expected = ANNUAL_DAYS if q.kind is PeriodKind.FISCAL_YEAR else QUARTER_DAYS
    return f.duration_days in expected


# Forms whose XBRL is the financial statements themselves. Other filings also carry XBRL that
# repeats statement values: since 2025 the pay-versus-performance table of a proxy (DEF 14A)
# reports net income, often rounded (JPMorgan FY2024: 58,500,000,000 against 58,471,000,000 in
# the 10-K). Being filed later, the proxy would win "latest", so other forms count only when no
# periodic report has a value for the period.
PERIODIC_FORMS = frozenset({"10-K", "10-Q", "10-KT", "10-QT", "20-F", "40-F"})


def is_periodic(form: str) -> bool:
    return form.removesuffix("/A") in PERIODIC_FORMS


def _statement_facts(facts: list[Fact]) -> list[Fact]:
    periodic = [f for f in facts if is_periodic(f.form)]
    return periodic or facts


def _select(facts: list[Fact], policy: SelectionPolicy) -> tuple[Fact, str]:
    ordered = sorted(facts, key=lambda f: (f.filed, f.accn))
    chosen = ordered[-1] if policy == "latest" else ordered[0]
    distinct = {f.val for f in facts}
    filings = len({f.accn for f in facts})
    if filings == 1:
        rule = "reported in one filing"
    elif len(distinct) == 1:
        rule = f"reported in {filings} filings with the same value"
    else:
        which = "most recent" if policy == "latest" else "original"
        rule = f"reported in {filings} filings with different values (restated); {which} shown"
    return chosen, rule


def _period_hints(concept: Concept, unit: str, cal: FiscalCalendar) -> list[str]:
    labels: set[tuple[int, str]] = set()
    for f in concept.units.get(unit, ()):
        label = cal.label(f)
        if label:
            labels.add(label)
    years = sorted({fy for fy, fp in labels if fp == "FY"})
    hints = []
    if years:
        hints.append(f"{concept.qname} has annual values for FY{years[0]} to FY{years[-1]}.")
    quarters = sorted(labels - {(y, "FY") for y in years})
    if quarters:
        recent = ", ".join(f"{fp} FY{fy}" for fy, fp in quarters[-4:])
        hints.append(f"Recent quarterly values: {recent}.")
    return hints


async def get_xbrl_fact(
    api: EdgarApi,
    ticker: str,
    concept: str,
    period: str,
    *,
    unit: str | None = None,
    filing_id: str | None = None,
    policy: SelectionPolicy = "latest",
) -> XbrlFactResult:
    company = await api.resolve(ticker)
    facts = await api.company_facts(company.cik)
    cal = FiscalCalendar.from_facts(facts)
    query = parse_period(period)
    candidates, default_unit = resolve_concepts(concept)
    only_accn = parse_filing_id(filing_id)[1] if filing_id else None

    base = XbrlFactResult(
        found=False,
        ticker=company.ticker,
        cik=company.cik,
        entity_name=facts.entity_name,
        requested_concept=concept,
        requested_period=query.describe(),
    )

    present = [c for c in (facts.get(q) for q in candidates) if c is not None]
    if not present:
        alts = similar_concepts(list(facts.concepts), concept.replace(":", " "))
        return base.model_copy(
            update={
                "message": f"{company.ticker} reports none of: {', '.join(candidates)}.",
                "hints": [
                    *(
                        [f"Similar concepts this company reports: {', '.join(alts)}"]
                        if alts
                        else []
                    ),
                    *succession_hints(company.cik),
                ],
            }
        )

    found: list[tuple[Concept, str, list[Fact]]] = []
    for c in present:
        chosen_unit = pick_unit(c, unit, default_unit)
        if chosen_unit is None:
            continue
        instant = is_instant_concept(c)
        hits = _statement_facts(
            [
                f
                for f in c.units[chosen_unit]
                if matches(f, query, cal, instant=instant)
                and (only_accn is None or f.accn == only_accn)
            ]
        )
        if hits:
            found.append((c, chosen_unit, hits))

    if not found:
        first = present[0]
        first_unit = pick_unit(first, unit, default_unit) or ""
        hints = _period_hints(first, first_unit, cal)
        if query.kind is PeriodKind.FISCAL_QUARTER and query.quarter == 4:
            hints.append(
                "Q4 is rarely reported on its own: compute FY minus the 9-month YTD value."
            )
        if only_accn:
            hints.append("The value may exist in other filings; retry without filing_id.")
        hints.extend(succession_hints(company.cik))
        return base.model_copy(
            update={
                "message": f"No {first.qname} value for {query.describe()}.",
                "hints": hints,
            }
        )

    concept_obj, chosen_unit, hits = found[0]
    chosen, rule = _select(hits, policy)
    label = cal.label(chosen)
    alternatives = _alternatives(chosen, hits, concept_obj.qname, chosen_unit)
    for other, other_unit, other_hits in found[1:]:
        best, _ = _select(other_hits, policy)
        if best.val != chosen.val:
            alternatives.append(ReportedValue.of(other.qname, other_unit, best))

    return base.model_copy(
        update={
            "found": True,
            "concept": concept_obj.qname,
            "label": concept_obj.label,
            "unit": chosen_unit,
            "value": chosen.val,
            "period_start": chosen.start,
            "period_end": chosen.end,
            "fiscal_year": label[0] if label else None,
            "fiscal_period": label[1] if label else None,
            "accn": chosen.accn,
            "form": chosen.form,
            "filed": chosen.filed,
            "filing_id": f"{company.cik}:{chosen.accn}",
            "source_url": concept_url(company.cik, concept_obj.taxonomy, concept_obj.tag),
            "filing_url": (
                f"https://www.sec.gov/Archives/edgar/data/{company.cik}/"
                f"{chosen.accn.replace('-', '')}/{chosen.accn}-index.htm"
            ),
            "selection": rule,
            "alternatives": alternatives,
        }
    )


def _alternatives(chosen: Fact, hits: Iterable[Fact], qname: str, unit: str) -> list[ReportedValue]:
    seen = {chosen.val}
    out = []
    for f in sorted(hits, key=lambda f: f.filed, reverse=True):
        if f.val not in seen:
            seen.add(f.val)
            out.append(ReportedValue.of(qname, unit, f))
    return out
