"""Periods: parse what a user asks for, and map it to the exact dates a company reported.

The trap this module exists for: in SEC's companyfacts, `fy`/`fp` describe the filing that
reported a value, not the period the value covers. A 10-K repeats two prior years, so
"fy=2025" facts include FY2023 numbers. We never select by `fy`/`fp`. Instead we build a fiscal
calendar: for each 10-K/10-Q we find the end date of its *current* period (the latest end date
among its full-length duration facts) and label that period with the filing's own fy/fp.
Lookups then match facts by exact start/end dates. This also gets non-calendar fiscal years
right (Apple ends in September; Walmart's "fiscal 2025" ended in January 2025).
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict, defaultdict
from datetime import date
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from tieout.sec.models import CompanyFacts, Fact

# 52/53-week fiscal years run 364 or 371 days; quarters 13 or 14 weeks (plus slack).
ANNUAL_DAYS = range(330, 401)
QUARTER_DAYS = range(80, 101)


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
    """A fiscal period as the company itself labeled it in a 10-K or 10-Q."""

    model_config = ConfigDict(frozen=True)

    fiscal_year: int
    fiscal_period: str  # FY, Q1, Q2, Q3
    start: date | None
    end: date
    accn: str
    form: str


def _is_full_length(fact: Fact, fp: str) -> bool:
    days = fact.duration_days
    if days is None:
        return False
    return days in ANNUAL_DAYS if fp == "FY" else days in QUARTER_DAYS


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
        meta: dict[str, tuple[int, str, str]] = {}
        spans: dict[str, list[tuple[date | None, date]]] = defaultdict(list)
        for concept in facts.concepts.values():
            if concept.taxonomy == "dei":
                continue  # cover-page facts (shares outstanding) are dated after period end
            for unit_facts in concept.units.values():
                for f in unit_facts:
                    if f.fy is None or f.fp is None:
                        continue
                    if not f.form.startswith(("10-K", "10-Q")):
                        continue
                    meta.setdefault(f.accn, (f.fy, f.fp, f.form))
                    if _is_full_length(f, f.fp):
                        spans[f.accn].append((f.start, f.end))

        # Each filing defines its current period directly, and its comparative periods by
        # position: in the FY N 10-K the second-latest annual end is FY N-1, and so on. The
        # inferred ones matter for the first XBRL years, whose own 10-Ks carry no XBRL.
        chosen: dict[tuple[int, str], tuple[tuple[bool, bool, int], FiscalPeriod]] = {}
        for accn, (fy, fp, form) in meta.items():
            if not spans[accn]:
                continue
            ends = sorted({e for _, e in spans[accn]}, reverse=True)
            previous: date | None = None
            for k, end in enumerate(ends):
                if previous is not None and (previous - end).days not in ANNUAL_DAYS:
                    break  # not a clean year-over-year comparative; stop inferring
                previous = end
                starts = Counter(s for s, e in spans[accn] if e == end)
                period = FiscalPeriod(
                    fiscal_year=fy - k,
                    fiscal_period=fp,
                    start=starts.most_common(1)[0][0],
                    end=end,
                    accn=accn,
                    form=form,
                )
                # Direct beats inferred; originals beat amendments; then more evidence.
                rank = (k == 0, not form.endswith("/A"), len(spans[accn]))
                key = (fy - k, fp)
                if key not in chosen or rank > chosen[key][0]:
                    chosen[key] = (rank, period)
        return cls({key: period for key, (_, period) in chosen.items()})
