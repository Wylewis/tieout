"""Periods: parse what a user asks for, and map it to the exact dates a company reported.

The trap this module exists for: in SEC's companyfacts, `fy`/`fp` describe the filing that
reported a value, not the period the value covers. A 10-K repeats two prior years, so
"fy=2025" facts include FY2023 numbers. We never select by `fy`/`fp`. Instead we build a fiscal
calendar: for each 10-K/10-Q we find the end date of its *current* period (the latest end date
among its full-length duration facts), and name every period it reports. Lookups then match facts
by exact start/end dates. This also gets non-calendar fiscal years right (Apple ends in
September; Walmart's "fiscal 2025" ended in January 2025).

Second trap: a filing's own `fy`/`fp` are not always right either. Walmart's older filings say
fy=2013 for the year that ended 2014-01-31, which Walmart calls fiscal 2014 (NVIDIA's do the
same for 2011-2014), and two of NVIDIA's 2010 10-Qs call their first quarter Q2. So periods are
named by their dates: fiscal years are counted in whole years back from one anchor, the latest
10-K, whose `fy` is the company's current naming and so the naming a user asks in; a quarter
is placed by how many quarters before its fiscal year end it ends.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from tieout.sec.models import CompanyFacts, Fact

# 52/53-week fiscal years run 364 or 371 days; quarters 13 or 14 weeks (plus slack).
ANNUAL_DAYS = range(330, 401)
QUARTER_DAYS = range(80, 101)
GREGORIAN_DAYS, GREGORIAN_YEARS = 146_097, 400  # mean calendar year, as exact integers
# A reported quarter may end this far from where whole quarters back from its fiscal year end
# put it: 52/53-week calendars drift by up to a week, and a 14-week quarter adds another.
QUARTER_SLACK_DAYS = 20


class PeriodKind(StrEnum):
    FISCAL_YEAR = "fiscal_year"
    FISCAL_QUARTER = "fiscal_quarter"
    INSTANT = "instant"
    RANGE = "range"


class PeriodQuery(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: PeriodKind
    text: str
    fiscal_year: int | None = None
    quarter: int | None = None
    start: date | None = None
    end: date | None = None

    def describe(self) -> str:
        match self.kind:
            case PeriodKind.FISCAL_YEAR:
                return f"FY{self.fiscal_year}"
            case PeriodKind.FISCAL_QUARTER:
                return f"Q{self.quarter} FY{self.fiscal_year}"
            case PeriodKind.INSTANT:
                return f"as of {self.end}"
            case PeriodKind.RANGE:
                return f"{self.start}..{self.end}"


def _year(token: str) -> int:
    value = int(token)
    return 2000 + value if value < 100 else value


_DATE = r"(\d{4}-\d{2}-\d{2})"
_PATTERNS: list[tuple[re.Pattern[str], PeriodKind]] = [
    (re.compile(rf"^{_DATE}\s*(?:\.\.|to|/|\u2013|\u2014)\s*{_DATE}$"), PeriodKind.RANGE),
    (re.compile(rf"^(?:as\s+of\s+|at\s+)?{_DATE}$"), PeriodKind.INSTANT),
    (
        re.compile(r"^q([1-4])\s*(?:of\s+)?(?:fy|fiscal(?:\s+year)?)?\s*'?(\d{4}|\d{2})$"),
        PeriodKind.FISCAL_QUARTER,
    ),
    (
        re.compile(r"^(?:fy|fiscal(?:\s+year)?)?\s*'?(\d{4}|\d{2})\s*-?\s*q([1-4])$"),
        PeriodKind.FISCAL_QUARTER,
    ),
    (re.compile(r"^(?:fy|fiscal(?:\s+year)?)\s*'?(\d{4}|\d{2})$"), PeriodKind.FISCAL_YEAR),
    (re.compile(r"^(\d{4})$"), PeriodKind.FISCAL_YEAR),
]


def parse_period(text: str) -> PeriodQuery:
    """Accepts FY2024, FY24, fiscal 2024, 2024, Q2 2024, 2024Q2, FY2024 Q2, 2024-09-28,
    as of 2024-09-28, and 2023-10-01..2024-09-28."""
    norm = " ".join(text.strip().lower().split())
    for pattern, kind in _PATTERNS:
        m = pattern.match(norm)
        if not m:
            continue
        g = m.groups()
        match kind:
            case PeriodKind.RANGE:
                start, end = date.fromisoformat(g[0]), date.fromisoformat(g[1])
                if start >= end:
                    break
                return PeriodQuery(kind=kind, text=text, start=start, end=end)
            case PeriodKind.INSTANT:
                return PeriodQuery(kind=kind, text=text, end=date.fromisoformat(g[0]))
            case PeriodKind.FISCAL_QUARTER:
                q, y = (g[0], g[1]) if norm.startswith("q") else (g[1], g[0])
                return PeriodQuery(kind=kind, text=text, fiscal_year=_year(y), quarter=int(q))
            case PeriodKind.FISCAL_YEAR:
                return PeriodQuery(kind=kind, text=text, fiscal_year=_year(g[0]))
    msg = (
        f"unrecognized period {text!r}. Use FY2024, Q2 2024, 2024-09-28 (instant) "
        "or 2023-10-01..2024-09-28 (range)."
    )
    raise ValueError(msg)


class FiscalPeriod(BaseModel):
    """A fiscal period, named the way the company names its fiscal years in its latest 10-K."""

    model_config = ConfigDict(frozen=True)

    fiscal_year: int
    fiscal_period: str  # FY, Q1, Q2, Q3
    start: date | None
    end: date
    accn: str
    form: str


Anchor = tuple[int, date]  # (fiscal year, end date) of the latest annual report
_Key = tuple[int, str]
_Rank = tuple[bool, bool, int]


@dataclass
class _Filing:
    """The full-length periods one 10-K (years) or 10-Q (quarters) reports."""

    fy: int
    fp: str
    form: str
    spans: list[tuple[date | None, date]] = field(default_factory=list)

    @property
    def annual(self) -> bool:
        return self.form.startswith("10-K")

    def ends(self) -> list[date]:
        return sorted({e for _, e in self.spans}, reverse=True)

    def period(self, accn: str, fiscal_year: int, fiscal_period: str, end: date) -> FiscalPeriod:
        starts = Counter(s for s, e in self.spans if e == end)
        return FiscalPeriod(
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            start=starts.most_common(1)[0][0],
            end=end,
            accn=accn,
            form=self.form,
        )

    def rank(self, end: date) -> _Rank:
        """A filing's own current period beats a comparative; originals beat amendments; then
        the filing with more evidence wins."""
        return end == self.ends()[0], not self.form.endswith("/A"), len(self.spans)


def _filings(facts: CompanyFacts) -> dict[str, _Filing]:
    filings: dict[str, _Filing] = {}
    for concept in facts.concepts.values():
        if concept.taxonomy == "dei":
            continue  # cover-page facts (shares outstanding) are dated after period end
        for unit_facts in concept.units.values():
            for f in unit_facts:
                if f.fy is None or f.fp is None or not f.form.startswith(("10-K", "10-Q")):
                    continue
                filing = filings.setdefault(f.accn, _Filing(f.fy, f.fp, f.form))
                full = ANNUAL_DAYS if filing.annual else QUARTER_DAYS
                # A period cannot be reported before it ends: a later end is an outlook.
                if f.duration_days in full and f.end <= f.filed:
                    filing.spans.append((f.start, f.end))
    return {accn: filing for accn, filing in filings.items() if filing.spans}


def _anchor(filings: Iterable[_Filing]) -> Anchor | None:
    """(fy, end) of the latest 10-K. Before a company's first 10-K, the latest 10-Q stands in:
    its fiscal year ends the quarters its fp says are left."""
    annual = [(f.ends()[0], not f.form.endswith("/A"), f.fy) for f in filings if f.annual]
    if annual:
        end, _, fy = max(annual)
        return fy, end
    quarterly = [(f.ends()[0], f.fy, f.fp) for f in filings if f.fp in {"Q1", "Q2", "Q3"}]
    if not quarterly:
        return None
    end, fy, fp = max(quarterly)
    quarters_left = 4 - int(fp[1])
    return fy, end + timedelta(days=quarters_left * GREGORIAN_DAYS // (4 * GREGORIAN_YEARS))


def fiscal_year_ending(end: date, anchor: Anchor) -> int:
    """The fiscal year that ends on `end`: whole years back from the anchor, rounded because a
    52/53-week calendar drifts by up to a week."""
    anchor_year, anchor_end = anchor
    scaled = (anchor_end - end).days * GREGORIAN_YEARS
    return anchor_year - (scaled + GREGORIAN_DAYS // 2) // GREGORIAN_DAYS


def quarter_ending(
    end: date, anchor: Anchor, years: Iterable[FiscalPeriod] = ()
) -> tuple[int, int] | None:
    """(fiscal year, quarter 1-3) of a quarter that ends on `end`, or None when `end` is not
    a quarter end. Counted back from the end of the fiscal year that contains it when a 10-K
    reported that year (exact, even across a change of fiscal year end), else from the anchor.
    """
    for year in years:
        if year.start is not None and year.start <= end < year.end:
            return _place(year.fiscal_year, (year.end - end).days * GREGORIAN_YEARS)
    anchor_year, anchor_end = anchor
    years_back, before_end = divmod((anchor_end - end).days * GREGORIAN_YEARS, GREGORIAN_DAYS)
    return _place(anchor_year - years_back, before_end)


def _place(fiscal_year: int, before_end: int) -> tuple[int, int] | None:
    """`before_end`: how long before its fiscal year end a quarter ends, in 1/400 days."""
    quarters = (4 * before_end + GREGORIAN_DAYS // 2) // GREGORIAN_DAYS
    off = abs(4 * before_end - quarters * GREGORIAN_DAYS)  # in 1/1600 days
    if quarters not in {1, 2, 3} or off > QUARTER_SLACK_DAYS * 4 * GREGORIAN_YEARS:
        return None  # a fiscal year end (Q4 comes from the 10-K), or no fiscal quarter at all
    return fiscal_year, 4 - quarters


def _keep(
    chosen: dict[_Key, tuple[_Rank, FiscalPeriod]], rank: _Rank, period: FiscalPeriod
) -> None:
    key = (period.fiscal_year, period.fiscal_period)
    if key not in chosen or rank > chosen[key][0]:
        chosen[key] = (rank, period)


def _fiscal_years(filings: dict[str, _Filing], anchor: Anchor) -> dict[_Key, FiscalPeriod]:
    """Each 10-K's current year, and the comparative years it repeats. Those matter for the
    first XBRL years, whose own 10-Ks carry no XBRL."""
    chosen: dict[_Key, tuple[_Rank, FiscalPeriod]] = {}
    for accn, filing in filings.items():
        if not filing.annual:
            continue
        previous: date | None = None
        for end in filing.ends():
            if previous is not None and (previous - end).days not in ANNUAL_DAYS:
                break  # not a clean year-over-year comparative; stop here
            previous = end
            period = filing.period(accn, fiscal_year_ending(end, anchor), "FY", end)
            _keep(chosen, filing.rank(end), period)
    return {key: period for key, (_, period) in chosen.items()}


def _quarters(
    filings: dict[str, _Filing], anchor: Anchor, years: list[FiscalPeriod]
) -> dict[_Key, FiscalPeriod]:
    """Every quarter a 10-Q reports, its own and the year-ago comparatives."""
    chosen: dict[_Key, tuple[_Rank, FiscalPeriod]] = {}
    for accn, filing in filings.items():
        if filing.annual:
            continue
        for end in filing.ends():
            place = quarter_ending(end, anchor, years)
            if place is not None:
                period = filing.period(accn, place[0], f"Q{place[1]}", end)
                _keep(chosen, filing.rank(end), period)
    return {key: period for key, (_, period) in chosen.items()}


class FiscalCalendar:
    _cache: ClassVar[OrderedDict[int, tuple[CompanyFacts, FiscalCalendar]]] = OrderedDict()
    CACHE_SIZE: ClassVar[int] = 64  # companies; EdgarApi keeps one CompanyFacts object per company

    def __init__(self, periods: dict[tuple[int, str], FiscalPeriod]) -> None:
        self._periods = periods
        self._by_end: dict[date, list[FiscalPeriod]] = defaultdict(list)
        for p in periods.values():
            self._by_end[p.end].append(p)

    def get(self, fiscal_year: int, fiscal_period: str) -> FiscalPeriod | None:
        return self._periods.get((fiscal_year, fiscal_period))

    def years(self) -> list[int]:
        return sorted({fy for fy, fp in self._periods if fp == "FY"})

    def label(self, fact: Fact) -> tuple[int, str] | None:
        """(fiscal_year, 'FY'|'Q1'..'Q4') for a fact whose dates line up with a known period."""
        for p in self._by_end.get(fact.end, []):
            if fact.is_instant:
                return p.fiscal_year, p.fiscal_period
            days = fact.duration_days
            if p.fiscal_period == "FY" and days in ANNUAL_DAYS:
                return p.fiscal_year, "FY"
            if days in QUARTER_DAYS:
                # A 3-month period ending on the fiscal year end is Q4.
                return p.fiscal_year, "Q4" if p.fiscal_period == "FY" else p.fiscal_period
        return None

    @classmethod
    def of(cls, facts: CompanyFacts) -> FiscalCalendar:
        """The calendar of `facts`, built once per CompanyFacts object.

        Building it reads every fact (hundreds of thousands for a large filer), and every
        lookup needs it. Keyed by identity: the cache holds the object, so ids are not reused.
        """
        hit = cls._cache.get(id(facts))
        if hit is not None and hit[0] is facts:
            cls._cache.move_to_end(id(facts))
            return hit[1]
        calendar = cls.from_facts(facts)
        cls._cache[id(facts)] = (facts, calendar)
        if len(cls._cache) > cls.CACHE_SIZE:
            cls._cache.popitem(last=False)
        return calendar

    @classmethod
    def from_facts(cls, facts: CompanyFacts) -> FiscalCalendar:
        filings = _filings(facts)
        anchor = _anchor(filings.values())
        if anchor is None:
            return cls({})
        years = _fiscal_years(filings, anchor)
        return cls(years | _quarters(filings, anchor, list(years.values())))
