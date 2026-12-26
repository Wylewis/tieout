"""TieOut-XBRL: questions whose exact answers are computed from what companies reported in XBRL.

Forty companies across sectors, split by company into dev (15) and test (25), eight questions
each, every question in English and in Spanish:

    kind        asks for                                              answer
    lookup      a reported value for a fiscal year                    USD millions / USD per share
    growth      the percentage change of a value between two years    percent, 1 decimal
    margin      gross, operating or net income over revenue           percent, 1 decimal
    ratio       current ratio, or total liabilities over equity       2 decimals
    cagr        compound annual growth of revenue over three years    percent, 1 decimal
    change      the change of a value between two years               USD millions, signed
    cross       one company's revenue over another's                  2 decimals
    missing     a value the company does not report, or a future year abstain

Gold values are read from SEC companyfacts with rules of their own, not with TieOut's
`get_xbrl_fact`, so a bug there cannot inflate scores:
- A fiscal year is a 10-K's current period: the facts that 10-K reports with an end date equal to
  its period of report (durations of 350-380 days, or instants). The latest 10-K's declared
  fiscal year focus names its year, and earlier 10-Ks are counted back from it (see
  `fiscal_labels`); the question also gives the end date, so no naming convention is assumed.
- A value is used only when every us-gaap tag TieOut's alias map lists for the metric agrees on
  it (or one tag alone reports it), and when no 10-K or 10-Q ever reported a different value for
  any of those tags and the same period: a restated year is left out, never filled in from
  another tag (Verizon's NetIncomeLoss and ProfitLoss differ by noncontrolling interests).
- Answers are computed with `fractions.Fraction` (CAGR's cube root with 40-digit `Decimal`),
  independently of TieOut's calculator.

XBRL data is public domain; the set is committed and its test half is locked by hash.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from tieout.sec.edgar import EdgarApi
from tieout.sec.models import CompanyFacts, Fact, Filing
from tieout.verify.quantity import Lang
from tieout.xbrl.concepts import METRICS

DATA_DIR = Path("evals/data/tieout_xbrl")
SEED = 2026
DEV_SIZE = 15
SINCE = date(2019, 1, 1)  # 10-Ks filed from here on: enough for four fiscal years and a CAGR
AS_OF = date(2026, 12, 7)  # version 2 of the set: later filings are ignored (decision 057)

Split = Literal["dev", "test"]
LANGS: tuple[Lang, Lang] = ("en", "es")
Kind = Literal["lookup", "growth", "margin", "ratio", "cagr", "change", "cross", "missing"]
GoldUnit = Literal["USD", "USD/shares", "percent", "number"]

# ticker -> name used in the questions; sectors in comments for the spread, not used in code
COMPANIES: dict[str, str] = {
    # technology
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "NVDA": "NVIDIA",
    "GOOGL": "Alphabet",
    "META": "Meta Platforms",
    "ORCL": "Oracle",
    "CSCO": "Cisco",
    "INTC": "Intel",
    "ADBE": "Adobe",
    "CRM": "Salesforce",
    # consumer
    "WMT": "Walmart",
    "TGT": "Target",
    "COST": "Costco",
    "HD": "Home Depot",
    "LOW": "Lowe's",
    "KO": "Coca-Cola",
    "PEP": "PepsiCo",
    "PG": "Procter & Gamble",
    "NKE": "Nike",
    "MCD": "McDonald's",
    "SBUX": "Starbucks",
    # health care
    "JNJ": "Johnson & Johnson",
    "PFE": "Pfizer",
    "MRK": "Merck",
    "UNH": "UnitedHealth Group",
    "ABT": "Abbott Laboratories",
    # industrials
    "CAT": "Caterpillar",
    "DE": "Deere",
    "HON": "Honeywell",
    "BA": "Boeing",
    "LMT": "Lockheed Martin",
    "UPS": "UPS",
    # energy
    "CVX": "Chevron",
    "COP": "ConocoPhillips",
    # financials
    "JPM": "JPMorgan Chase",
    "BAC": "Bank of America",
    "GS": "Goldman Sachs",
    # telecom
    "VZ": "Verizon",
    "T": "AT&T",
    # utilities
    "DUK": "Duke Energy",
}

FLOW = (
    "revenue",
    "net_income",
    "operating_income",
    "gross_profit",
    "cost_of_revenue",
    "operating_cash_flow",
    "eps_diluted",
    "research_and_development",
)
INSTANT = (
    "total_assets",
    "total_liabilities",
    "stockholders_equity",
    "current_assets",
    "current_liabilities",
    "cash",
)
_METRICS = {m.name: m for m in METRICS}
YEAR_DAYS = (350, 380)  # a fiscal year's length, 52/53-week years included
PERIODIC_FORMS = ("10-K", "10-Q")  # and their amendments: the reports restatements are read from

# Characters written as escapes (CLAUDE.md): Spanish accents and the inverted question mark.
_A = "\N{LATIN SMALL LETTER A WITH ACUTE}"
_E = "\N{LATIN SMALL LETTER E WITH ACUTE}"
_O = "\N{LATIN SMALL LETTER O WITH ACUTE}"
_Q = "\N{INVERTED QUESTION MARK}"
_DOLARES = f"d{_O}lares"
_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_MONTHS_ES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def possessive(name: str) -> str:
    """Apple's, Goldman Sachs', McDonald's (already possessive)."""
    if name.endswith("'s"):
        return name
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def say_date(d: date, lang: Lang) -> str:
    if lang == "en":
        return f"{_MONTHS_EN[d.month - 1]} {d.day}, {d.year}"
    return f"{d.day} de {_MONTHS_ES[d.month - 1]} de {d.year}"


# metric -> (English phrase, Spanish phrase with article, Spanish phrase is plural)
METRIC_WORDS: dict[str, tuple[str, str, bool]] = {
    "revenue": ("revenue", "los ingresos", True),
    "net_income": ("net income", "la utilidad neta", False),
    "operating_income": ("operating income", "la utilidad operativa", False),
    "gross_profit": ("gross profit", "la utilidad bruta", False),
    "cost_of_revenue": ("cost of revenue", "el costo de ventas", False),
    "operating_cash_flow": (
        "net cash provided by operating activities",
        f"el flujo de efectivo neto de las actividades de operaci{_O}n",
        False,
    ),
    "eps_diluted": (
        "diluted earnings per share",
        f"la utilidad diluida por acci{_O}n",
        False,
    ),
    "research_and_development": (
        "research and development expense",
        f"el gasto en investigaci{_O}n y desarrollo",
        False,
    ),
    "total_assets": ("total assets", "los activos totales", True),
    "total_liabilities": ("total liabilities", "los pasivos totales", True),
    "stockholders_equity": (
        "total stockholders' equity",
        "el patrimonio total de los accionistas",
        False,
    ),
    "cash": ("cash and cash equivalents", "el efectivo y equivalentes de efectivo", False),
}


# --------------------------------------------------------------------------------------------
# Data model (what is committed)
# --------------------------------------------------------------------------------------------


class GoldInput(BaseModel):
    ticker: str
    metric: str
    tag: str
    fy: int
    start: date | None
    end: date
    value: Decimal
    accn: str


class Gold(BaseModel):
    value: Decimal
    unit: GoldUnit
    tolerance: Decimal  # half a unit of the precision the question asks for
    expression: str  # how the value was computed, over the inputs' names a, b, ...
    inputs: list[GoldInput]


class XbrlItem(BaseModel):
    id: str  # question id + language: "xbrl-aapl-growth-en"
    question_id: str
    split: Split
    lang: Lang
    kind: Kind
    tickers: list[str]
    question: str
    answerable: bool
    gold: Gold | None  # None when the right answer is to abstain
    note: str = ""  # for unanswerable items: why


# --------------------------------------------------------------------------------------------
# Fiscal-year values from companyfacts
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Annual:
    metric: str
    tag: str
    unit: str
    fy: int
    start: date | None
    end: date
    value: Decimal
    accn: str

    def as_input(self, ticker: str) -> GoldInput:
        return GoldInput(
            ticker=ticker,
            metric=self.metric,
            tag=self.tag,
            fy=self.fy,
            start=self.start,
            end=self.end,
            value=self.value,
            accn=self.accn,
        )


@dataclass
class CompanyData:
    ticker: str
    name: str
    values: dict[tuple[str, int], Annual]  # (metric, fy) -> value
    year_ends: dict[int, date]  # fy -> end of that fiscal year
    absent: set[str]  # metrics none of whose tags the company ever reported
    dropped: Counter[str] = field(default_factory=Counter)  # why candidate values were left out

    def get(self, metric: str, fy: int) -> Annual | None:
        return self.values.get((metric, fy))

    @property
    def latest(self) -> int:
        return max(self.year_ends)


def _whole_year(start: date | None, end: date, *, instant: bool) -> bool:
    """An instant for a balance-sheet metric; a span of one fiscal year for the others."""
    if instant:
        return start is None
    return start is not None and YEAR_DAYS[0] <= (end - start).days <= YEAR_DAYS[1]


def fiscal_labels(facts: CompanyFacts, tenks: Sequence[Filing]) -> dict[date, int]:
    """Each 10-K's period end -> its fiscal year name.

    10-Ks whose periods end about a year apart are counted back from the latest: the k-th one
    before it is the latest's year minus k. The latest's year is the name most 10-Ks agree on
    (each 10-K's declared fiscal year focus plus k). A vote survives a filer's slip in any one
    filing: Honeywell's 10-K for 2021 declares 2020, and Salesforce's for fiscal 2026 declares
    2025.
    """
    reports = {f.accession_number: f.report_date for f in tenks if f.report_date is not None}
    declared: dict[date, Counter[int]] = defaultdict(Counter)
    for concept in facts.concepts.values():
        for entries in concept.units.values():
            for e in entries:
                if reports.get(e.accn) == e.end and e.fy is not None:
                    declared[e.end][e.fy] += 1
    ends = sorted(set(reports.values()), reverse=True)
    run = ends[:1]
    for later, earlier in itertools.pairwise(ends):
        if not YEAR_DAYS[0] <= (later - earlier).days <= YEAR_DAYS[1]:
            break  # a gap or a change of fiscal year end: stop counting
        run.append(earlier)
    anchors: Counter[int] = Counter(
        declared[end].most_common(1)[0][0] + k for k, end in enumerate(run) if declared[end]
    )
    if not anchors:
        return {}
    anchor = anchors.most_common(1)[0][0]
    if anchor not in (run[0].year, run[0].year - 1):
        return {}
    return {end: anchor - k for k, end in enumerate(run)}


Period = tuple[date | None, date]  # (start, end); start is None for an instant


def _periodic_values(entries: Sequence[Fact]) -> dict[Period, set[Decimal]]:
    """Every value one tag was reported with, by period, in 10-Ks and 10-Qs (amendments too)."""
    by_period: dict[Period, set[Decimal]] = defaultdict(set)
    for e in entries:
        # 10-Ks and 10-Qs only: a proxy statement's pay-versus-performance table may tag
        # consolidated net income as NetIncomeLoss (Verizon's DEF 14A does).
        if e.form.startswith(PERIODIC_FORMS):
            by_period[(e.start, e.end)].add(e.val)
    return by_period


def _current_values(
    metric: str,
    tag: str,
    entries: Sequence[Fact],
    *,
    reports: dict[str, date],
    labels: dict[date, int],
    dropped: Counter[str],
) -> tuple[list[Annual], set[int]]:
    """One tag's values for the current period of each 10-K that reports it, and the fiscal
    years it reported two values for (restated) in its periodic reports."""
    unit = _METRICS[metric].unit
    by_period = _periodic_values(entries)
    out = []
    restated: set[int] = set()
    for e in entries:
        if reports.get(e.accn) != e.end or e.end not in labels:
            continue
        if not _whole_year(e.start, e.end, instant=metric in INSTANT):
            continue
        if len(by_period[(e.start, e.end)]) > 1:
            dropped["restated or reported with two values"] += 1
            restated.add(labels[e.end])
            continue
        if e.fy is not None and e.fy != labels[e.end]:
            dropped["a 10-K's own fiscal year focus differs from the count (kept)"] += 1
        out.append(Annual(metric, tag, unit, labels[e.end], e.start, e.end, e.val, e.accn))
    return out, restated


def annual_values(
    ticker: str, name: str, facts: CompanyFacts, tenks: Sequence[Filing]
) -> CompanyData:
    """Every usable fiscal-year value of the metrics above, by the rules in the module doc."""
    reports = {f.accession_number: f.report_date for f in tenks if f.report_date is not None}
    labels = fiscal_labels(facts, tenks)
    values: dict[tuple[str, int], Annual] = {}
    absent: set[str] = set()
    dropped: Counter[str] = Counter()

    for metric in (*FLOW, *INSTANT):
        spec = _METRICS[metric]
        by_fy: dict[int, dict[str, Annual]] = defaultdict(dict)  # fy -> tag -> value
        restated: set[int] = set()
        seen: dict[Period, set[Decimal]] = defaultdict(set)  # every tag, every periodic report
        reported = False
        for tag in spec.candidates:
            concept = facts.get(tag)
            entries = concept.units.get(spec.unit, ()) if concept is not None else ()
            reported = reported or bool(entries)
            current, twice = _current_values(
                metric, tag, entries, reports=reports, labels=labels, dropped=dropped
            )
            restated |= twice
            for a in current:
                by_fy[a.fy].setdefault(tag, a)
            for period, vals in _periodic_values(entries).items():
                seen[period] |= vals
        if not reported:
            absent.add(metric)
        for fy, tags in by_fy.items():
            if fy in restated:  # never fall back to another tag of a metric that was restated
                dropped["another tag of the metric was restated"] += 1
                continue
            if len({a.value for a in tags.values()}) != 1:
                dropped["tags of the metric disagree"] += 1
                continue
            chosen = tags[next(t for t in spec.candidates if t in tags)]
            # A tag may report the period only as a prior-year column of a later report
            # (Chevron's CashAndCashEquivalentsAtCarryingValue for 2021-12-31).
            if len(seen[(chosen.start, chosen.end)]) != 1:
                dropped["another tag reported another value for the period"] += 1
                continue
            values[(metric, fy)] = chosen

    year_ends = {fy: end for end, fy in labels.items()}
    return CompanyData(ticker, name, values, year_ends, absent, dropped)


def filed_by(facts: CompanyFacts, as_of: date) -> CompanyFacts:
    """The facts SEC had by `as_of`, so a rebuild does not depend on the day it runs."""
    concepts = {
        name: c.model_copy(
            update={
                "units": {
                    unit: type(rows)(f for f in rows if f.filed <= as_of)
                    for unit, rows in c.units.items()
                }
            }
        )
        for name, c in facts.concepts.items()
    }
    return facts.model_copy(update={"concepts": concepts})


async def load_company(api: EdgarApi, ticker: str, as_of: date = AS_OF) -> CompanyData:
    company = await api.resolve(ticker)
    tenks = [
        f
        async for f in api.iter_filings(company.cik, since=SINCE)
        if f.form == "10-K" and SINCE <= f.filing_date <= as_of
    ]
    facts = filed_by(await api.company_facts(company.cik), as_of)
    return annual_values(ticker, COMPANIES[ticker], facts, tenks)


# --------------------------------------------------------------------------------------------
# Exact answers
# --------------------------------------------------------------------------------------------


def _frac(d: Decimal) -> Fraction:
    return Fraction(d)


def _dec(f: Fraction) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 40
        return Decimal(f.numerator) / Decimal(f.denominator)


def pct_change(a: Decimal, b: Decimal) -> Decimal:
    return _dec((_frac(b) - _frac(a)) / abs(_frac(a)) * 100)


def ratio(a: Decimal, b: Decimal) -> Decimal:
    return _dec(_frac(a) / _frac(b))


def share(a: Decimal, b: Decimal) -> Decimal:
    return _dec(_frac(a) / _frac(b) * 100)


def cagr(first: Decimal, last: Decimal, years: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 40
        return ((last / first) ** (Decimal(1) / Decimal(years)) - 1) * 100


MILLION_TOL = Decimal(500_000)
PCT_TOL = Decimal("0.05")
RATIO_TOL = Decimal("0.005")
CENT_TOL = Decimal("0.005")


# --------------------------------------------------------------------------------------------
# Questions
# --------------------------------------------------------------------------------------------

_FORMAT: dict[str, dict[Lang, str]] = {
    "millions": {"en": "Answer in USD millions.", "es": f"Responde en millones de {_DOLARES}."},
    "per_share": {
        "en": "Answer in US dollars per share.",
        "es": f"Responde en {_DOLARES} por acci{_O}n.",
    },
    "percent": {
        "en": "Answer in percent, rounded to one decimal place.",
        "es": "Responde en porcentaje, con un decimal.",
    },
    "two_places": {"en": "Round to two decimal places.", "es": "Redondea a dos decimales."},
}


def _ask_value(metric: str, co: str, fy: int, end: date | None, lang: Lang) -> str:
    """'What was Apple's revenue for fiscal 2025 (the fiscal year ended ...)?', in `lang`."""
    en, es, plural = METRIC_WORDS[metric]
    instant = metric in INSTANT
    if lang == "en":
        if end is None:
            when = f"for fiscal {fy}"
        elif instant:
            when = f"at the end of fiscal {fy} ({say_date(end, 'en')})"
        else:
            when = f"for fiscal {fy} (the fiscal year ended {say_date(end, 'en')})"
        return f"What was {possessive(co)} {en} {when}?"
    verb = f"Cu{_A}les fueron" if plural else f"Cu{_A}l fue"
    if end is None:
        when = f"en el ejercicio fiscal {fy}"
    elif instant:
        when = f"al cierre del ejercicio fiscal {fy} ({say_date(end, 'es')})"
    else:
        when = f"en el ejercicio fiscal {fy} (terminado el {say_date(end, 'es')})"
    return f"{_Q}{verb} {es} de {co} {when}?"


def _value_format(metric: str) -> tuple[str, GoldUnit, Decimal]:
    if _METRICS[metric].unit == "USD/shares":
        return "per_share", "USD/shares", CENT_TOL
    return "millions", "USD", MILLION_TOL


@dataclass(frozen=True)
class Draft:
    """One question before it is written in both languages."""

    kind: Kind
    tickers: tuple[str, ...]
    text: dict[Lang, str]
    gold: Gold | None
    note: str = ""


def lookup(c: CompanyData, metric: str, fy: int) -> Draft | None:
    a = c.get(metric, fy)
    if a is None:
        return None
    fmt, unit, tol = _value_format(metric)
    text: dict[Lang, str] = {
        lang: f"{_ask_value(metric, c.name, fy, a.end, lang)} {_FORMAT[fmt][lang]}"
        for lang in LANGS
    }
    gold = Gold(
        value=a.value, unit=unit, tolerance=tol, expression="a", inputs=[a.as_input(c.ticker)]
    )
    return Draft("lookup", (c.ticker,), text, gold)


def growth(c: CompanyData, metric: str, fy: int) -> Draft | None:
    a, b = c.get(metric, fy - 1), c.get(metric, fy)
    if a is None or b is None or a.value <= 0:
        return None
    en, es, plural = METRIC_WORDS[metric]
    own = possessive(c.name)
    text: dict[Lang, str] = {
        "en": f"By what percentage did {own} {en} change from fiscal {fy - 1} to fiscal "
        f"{fy} (the fiscal year ended {say_date(b.end, 'en')})? {_FORMAT['percent']['en']}",
        "es": f"{_Q}En qu{_E} porcentaje {'variaron' if plural else 'vari' + _O} {es} de "
        f"{c.name} entre el ejercicio fiscal {fy - 1} y el {fy} (terminado el "
        f"{say_date(b.end, 'es')})? {_FORMAT['percent']['es']}",
    }
    gold = Gold(
        value=pct_change(a.value, b.value),
        unit="percent",
        tolerance=PCT_TOL,
        expression="pct_change(a, b)",
        inputs=[a.as_input(c.ticker), b.as_input(c.ticker)],
    )
    return Draft("growth", (c.ticker,), text, gold)


_MARGINS: dict[str, tuple[str, str, str, str]] = {
    # numerator -> English name, English numerator, Spanish name, Spanish numerator
    "gross_profit": ("gross margin", "gross profit", "margen bruto", "la utilidad bruta"),
    "operating_income": (
        "operating margin",
        "operating income",
        "margen operativo",
        "la utilidad operativa",
    ),
    "net_income": ("net margin", "net income", "margen neto", "la utilidad neta"),
}


def margin(c: CompanyData, numerator: str, fy: int) -> Draft | None:
    num, rev = c.get(numerator, fy), c.get("revenue", fy)
    if num is None or rev is None or rev.value <= 0:
        return None
    name_en, num_en, name_es, num_es = _MARGINS[numerator]
    own = possessive(c.name)
    text: dict[Lang, str] = {
        "en": f"What was {own} {name_en} ({num_en} as a percentage of revenue) for fiscal "
        f"{fy} (the fiscal year ended {say_date(rev.end, 'en')})? {_FORMAT['percent']['en']}",
        "es": f"{_Q}Cu{_A}l fue el {name_es} de {c.name} ({num_es} como porcentaje de los "
        f"ingresos) en el ejercicio fiscal {fy} (terminado el {say_date(rev.end, 'es')})? "
        f"{_FORMAT['percent']['es']}",
    }
    gold = Gold(
        value=share(num.value, rev.value),
        unit="percent",
        tolerance=PCT_TOL,
        expression="a / b * 100",
        inputs=[num.as_input(c.ticker), rev.as_input(c.ticker)],
    )
    return Draft("margin", (c.ticker,), text, gold)


_RATIOS: dict[tuple[str, str], tuple[str, str]] = {
    ("current_assets", "current_liabilities"): (
        "current ratio (current assets divided by current liabilities)",
        f"raz{_O}n corriente (activos corrientes divididos por pasivos corrientes)",
    ),
    ("total_liabilities", "stockholders_equity"): (
        "ratio of total liabilities to total stockholders' equity",
        f"raz{_O}n entre los pasivos totales y el patrimonio total de los accionistas",
    ),
}


def balance_ratio(c: CompanyData, pair: tuple[str, str], fy: int) -> Draft | None:
    a, b = c.get(pair[0], fy), c.get(pair[1], fy)
    if a is None or b is None or b.value <= 0:
        return None
    en, es = _RATIOS[pair]
    own = possessive(c.name)
    text: dict[Lang, str] = {
        "en": f"What was {own} {en} at the end of fiscal {fy} ({say_date(a.end, 'en')})? "
        f"{_FORMAT['two_places']['en']}",
        "es": f"{_Q}Cu{_A}l fue la {es} de {c.name} al cierre del ejercicio fiscal {fy} "
        f"({say_date(a.end, 'es')})? {_FORMAT['two_places']['es']}",
    }
    gold = Gold(
        value=ratio(a.value, b.value),
        unit="number",
        tolerance=RATIO_TOL,
        expression="a / b",
        inputs=[a.as_input(c.ticker), b.as_input(c.ticker)],
    )
    return Draft("ratio", (c.ticker,), text, gold)


def revenue_cagr(c: CompanyData, fy: int, years: int = 3) -> Draft | None:
    a, b = c.get("revenue", fy - years), c.get("revenue", fy)
    if a is None or b is None or a.value <= 0 or b.value <= 0:
        return None
    own = possessive(c.name)
    text: dict[Lang, str] = {
        "en": f"What was the compound annual growth rate of {own} revenue from fiscal "
        f"{fy - years} to fiscal {fy} (the fiscal year ended {say_date(b.end, 'en')})? "
        f"{_FORMAT['percent']['en']}",
        "es": f"{_Q}Cu{_A}l fue la tasa de crecimiento anual compuesta de los ingresos de "
        f"{c.name} entre el ejercicio fiscal {fy - years} y el {fy} (terminado el "
        f"{say_date(b.end, 'es')})? {_FORMAT['percent']['es']}",
    }
    gold = Gold(
        value=cagr(a.value, b.value, years),
        unit="percent",
        tolerance=PCT_TOL,
        expression=f"cagr(a, b, {years})",
        inputs=[a.as_input(c.ticker), b.as_input(c.ticker)],
    )
    return Draft("cagr", (c.ticker,), text, gold)


def change(c: CompanyData, metric: str, fy: int) -> Draft | None:
    a, b = c.get(metric, fy - 1), c.get(metric, fy)
    if a is None or b is None or _METRICS[metric].unit != "USD" or a.value == b.value:
        return None
    en, es, plural = METRIC_WORDS[metric]
    verbs = "aumentaron o disminuyeron" if plural else f"aument{_O} o disminuy{_O}"
    own = possessive(c.name)
    text: dict[Lang, str] = {
        "en": f"By how much did {own} {en} increase or decrease from fiscal {fy - 1} to "
        f"fiscal {fy} (the fiscal year ended {say_date(b.end, 'en')})? "
        f"{_FORMAT['millions']['en']}",
        "es": f"{_Q}Cu{_A}nto {verbs} {es} de {c.name} entre el ejercicio fiscal {fy - 1} y el "
        f"{fy} (terminado el {say_date(b.end, 'es')})? {_FORMAT['millions']['es']}",
    }
    gold = Gold(
        value=b.value - a.value,
        unit="USD",
        tolerance=MILLION_TOL,
        expression="b - a",
        inputs=[a.as_input(c.ticker), b.as_input(c.ticker)],
    )
    return Draft("change", (c.ticker,), text, gold)


def cross(c: CompanyData, d: CompanyData) -> Draft | None:
    """c's revenue over d's, for the latest calendar year in which both fiscal years ended."""

    def ended_in(company: CompanyData, year: int) -> int | None:
        fys = [fy for fy, e in company.year_ends.items() if e.year == year]
        return fys[0] if len(fys) == 1 else None  # a 52/53-week year can end twice in one year

    for year in sorted({e.year for e in c.year_ends.values()}, reverse=True):
        fa, fb = ended_in(c, year), ended_in(d, year)
        if fa is None or fb is None:
            continue
        a, b = c.get("revenue", fa), d.get("revenue", fb)
        if a is None or b is None or b.value <= 0:
            continue
        own = possessive(c.name)
        theirs = possessive(d.name)
        text: dict[Lang, str] = {
            "en": f"What was the ratio of {own} revenue to {theirs} revenue, each for "
            f"its fiscal year that ended in {year} ({c.name}: {say_date(a.end, 'en')}; "
            f"{d.name}: {say_date(b.end, 'en')})? {_FORMAT['two_places']['en']}",
            "es": f"{_Q}Cu{_A}l fue la raz{_O}n entre los ingresos de {c.name} y los de "
            f"{d.name}, cada empresa en su ejercicio fiscal terminado en {year} ({c.name}: "
            f"{say_date(a.end, 'es')}; {d.name}: {say_date(b.end, 'es')})? "
            f"{_FORMAT['two_places']['es']}",
        }
        gold = Gold(
            value=ratio(a.value, b.value),
            unit="number",
            tolerance=RATIO_TOL,
            expression="a / b",
            inputs=[a.as_input(c.ticker), b.as_input(d.ticker)],
        )
        return Draft("cross", (c.ticker, d.ticker), text, gold)
    return None


def missing(c: CompanyData) -> Draft:
    """Gross profit where it does not exist (no cost of revenue either: banks, UPS), or else a
    fiscal year that has not ended. A metric merely absent from the alias map's tags is not used:
    a company may report it under a tag the map lacks (Adobe's R&D)."""
    fy = c.latest
    if {"gross_profit", "cost_of_revenue"} <= c.absent:
        end = c.year_ends[fy]
        text: dict[Lang, str] = {
            lang: f"{_ask_value('gross_profit', c.name, fy, end, lang)} {_FORMAT['millions'][lang]}"
            for lang in LANGS
        }
        note = f"{c.ticker} reports neither gross profit nor a cost of revenue"
        return Draft("missing", (c.ticker,), text, None, note)
    future = fy + 2
    future_text: dict[Lang, str] = {
        lang: f"{_ask_value('revenue', c.name, future, None, lang)} {_FORMAT['millions'][lang]}"
        for lang in LANGS
    }
    note = f"fiscal {future} has not ended: the latest 10-K covers fiscal {fy}"
    return Draft("missing", (c.ticker,), future_text, None, note)


LOOKUP_METRICS = (
    "revenue",
    "net_income",
    "operating_income",
    "operating_cash_flow",
    "eps_diluted",
    "total_assets",
    "total_liabilities",
    "stockholders_equity",
    "research_and_development",
    "cash",
)
GROWTH_METRICS = (
    "revenue",
    "net_income",
    "operating_income",
    "operating_cash_flow",
    "eps_diluted",
)
CHANGE_METRICS = (
    "revenue",
    "net_income",
    "operating_income",
    "operating_cash_flow",
    "total_assets",
)
PER_COMPANY = 8


def company_drafts(c: CompanyData, partner: CompanyData | None, rng: random.Random) -> list[Draft]:
    """Eight questions about one company: seven answerable, one to abstain on."""
    years = sorted(c.year_ends, reverse=True)
    recent = years[:2]

    def first(options: Iterable[Draft | None]) -> Draft | None:
        return next((d for d in options if d is not None), None)

    def shuffled(xs: Sequence[str]) -> list[str]:
        out = list(xs)
        rng.shuffle(out)
        return out

    fy = rng.choice(recent)
    candidates: list[Draft | None] = [
        first(lookup(c, m, y) for m in shuffled(LOOKUP_METRICS) for y in (fy, *years)),
        first(growth(c, m, y) for m in shuffled(GROWTH_METRICS) for y in (fy, *years)),
        first(margin(c, m, y) for m in shuffled(list(_MARGINS)) for y in (fy, *years)),
        first(balance_ratio(c, p, y) for p in shuffled_pairs(rng) for y in (fy, *years)),
        first(revenue_cagr(c, y) for y in (fy, *years)),
        first(change(c, m, y) for m in shuffled(CHANGE_METRICS) for y in (fy, *years)),
        cross(c, partner) if partner is not None else None,
    ]
    drafts = [d for d in candidates if d is not None]
    used = {(d.kind, d.text["en"]) for d in drafts}
    # Fill up with more lookups when a company lacks a kind (banks have no gross margin).
    for m in shuffled(LOOKUP_METRICS):
        for y in years:
            if len(drafts) >= PER_COMPANY - 1:
                break
            d = lookup(c, m, y)
            if d is not None and (d.kind, d.text["en"]) not in used:
                drafts.append(d)
                used.add((d.kind, d.text["en"]))
    drafts.append(missing(c))
    return drafts


def shuffled_pairs(rng: random.Random) -> list[tuple[str, str]]:
    pairs = list(_RATIOS)
    rng.shuffle(pairs)
    return pairs


def split_companies(tickers: Sequence[str], seed: int = SEED) -> dict[Split, list[str]]:
    order = sorted(tickers)
    random.Random(seed).shuffle(order)  # noqa: S311 - a reproducible split, not a secret
    return {"dev": sorted(order[:DEV_SIZE]), "test": sorted(order[DEV_SIZE:])}


def build_items(companies: dict[str, CompanyData], seed: int = SEED) -> dict[Split, list[XbrlItem]]:
    splits = split_companies(list(companies), seed)
    out: dict[Split, list[XbrlItem]] = {}
    for split, tickers in splits.items():
        items: list[XbrlItem] = []
        for i, ticker in enumerate(tickers):
            c = companies[ticker]
            partner = companies[tickers[(i + 1) % len(tickers)]]
            rng = random.Random(f"{seed}-{ticker}")  # noqa: S311 - reproducible choices
            counts: Counter[str] = Counter()
            for d in company_drafts(c, partner, rng):
                counts[d.kind] += 1
                suffix = "" if counts[d.kind] == 1 else f"{counts[d.kind]}"
                qid = f"xbrl-{ticker.lower()}-{d.kind}{suffix}"
                items.extend(
                    XbrlItem(
                        id=f"{qid}-{lang}",
                        question_id=qid,
                        split=split,
                        lang=lang,
                        kind=d.kind,
                        tickers=list(d.tickers),
                        question=d.text[lang],
                        answerable=d.gold is not None,
                        gold=d.gold,
                        note=d.note,
                    )
                    for lang in LANGS
                )
        out[split] = items
    return out


# --------------------------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------------------------


def split_path(split: Split, root: Path = DATA_DIR) -> Path:
    return root / f"{split}.jsonl"


def lock_path(root: Path = DATA_DIR) -> Path:
    return root / "test.sha256"


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_items(items: dict[Split, list[XbrlItem]], root: Path = DATA_DIR) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for split, rows in items.items():
        lines = [json.dumps(r.model_dump(mode="json"), ensure_ascii=False) for r in rows]
        split_path(split, root).write_text("\n".join(lines) + "\n", encoding="utf-8")
    lock_path(root).write_text(file_hash(split_path("test", root)) + "\n")


def read_items(split: Split, root: Path = DATA_DIR) -> list[XbrlItem]:
    path = split_path(split, root)
    return [
        XbrlItem.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def held_out_intact(root: Path = DATA_DIR) -> bool:
    """The test split is byte for byte the one locked when it was built."""
    return file_hash(split_path("test", root)) == lock_path(root).read_text().strip()


def end_dates_ok(c: CompanyData) -> bool:
    """Fiscal years named in order of their end dates, about a year apart."""
    ordered = sorted(c.year_ends.items())
    return all(
        e2 > e1 and timedelta(days=YEAR_DAYS[0]) <= e2 - e1 <= timedelta(days=YEAR_DAYS[1])
        for (_, e1), (_, e2) in itertools.pairwise(ordered)
    )
