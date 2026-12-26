"""tie_out: check one figure against what the company reported to SEC.

A claim is a figure as written ("$391.0 billion") plus where it is said to come from: an XBRL
concept and period, a filing (and optionally an Item in it), or a calculation over other
figures. The verdict is one of three statuses, each with a reason code and its evidence:

- `verified_xbrl`: a value the company reported in XBRL for that concept and period agrees
  with the figure at the precision it is stated (half a unit of its last digit).
- `found_in_text`: no XBRL value backs it, but the figure is printed in the cited filing.
  Weaker on purpose: a number in a document says nothing about which period or line it is.
- `unverifiable`: nothing backs it, or the evidence disagrees; the reason says how.

Two rules keep "verified" honest:
1. An XBRL disagreement is final. When the company reported a different value for the concept
   and period, finding the claimed number elsewhere in the filing does not rescue it: that is
   exactly how a wrong-year figure would be laundered into `found_in_text`.
2. Evidence must be at least as precise as the claim: "$391.04 billion" is not backed by a
   sentence that says "$391.0 billion".

Derived figures (growth, margins, ratios) are recomputed with `calculate` from the values the
evidence holds, never from the rounded values the claim states, and take the weakest status of
their inputs. No step here calls a language model: the same claim always gets the same verdict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from tieout.calc.engine import CalcError, calculate
from tieout.errors import NotFoundError, SecNotFoundError
from tieout.filings.numbers import DASHES, parse_number
from tieout.filings.parse import ParsedDocument, TableData
from tieout.filings.sections import SectionReader
from tieout.sec.edgar import EdgarApi, parse_filing_id
from tieout.sec.models import Company, Fact, accession_nodash, concept_url
from tieout.sec.successions import SUCCESSIONS
from tieout.verify.quantity import Lang, Quantity, QuantityError, half_unit_of, parse_quantity
from tieout.xbrl.concepts import resolve_concepts
from tieout.xbrl.facts import (
    ReportedValue,
    XbrlFactResult,
    get_xbrl_fact,
    is_instant_concept,
    is_periodic,
    normalize_unit,
)
from tieout.xbrl.periods import (
    ANNUAL_DAYS,
    QUARTER_DAYS,
    FiscalCalendar,
    PeriodKind,
    PeriodQuery,
    parse_period,
)

Status = Literal["verified_xbrl", "found_in_text", "unverifiable"]
Reason = Literal[
    "match",  # agrees with the value XBRL selects for the concept and period
    "matches_alternative",  # agrees with another value reported for them (original, restated)
    "text_match",  # printed in the cited filing; no XBRL value backs it
    "unparseable",  # the figure cannot be read without guessing
    "invalid_claim",  # unknown entity, concept, period, filing or item; bad expression
    "entity_mismatch",  # the cited filing belongs to another company
    "no_evidence",  # nothing to compare with
    "contradicted",  # XBRL has a value for the concept and period, and it differs
    "scale_mismatch",  # off by a power of 1,000 (thousands, millions, billions)
    "sign_mismatch",  # right magnitude, opposite sign
    "period_mismatch",  # the value belongs to another period of the same concept
    "unit_mismatch",  # a percentage against an amount, shares against dollars
    "calc_mismatch",  # recomputing from the reported inputs gives another value
    "input_unverifiable",  # an input of the calculation is not backed
]

STRENGTH: dict[Status, int] = {"unverifiable": 0, "found_in_text": 1, "verified_xbrl": 2}
DISAGREEMENTS = frozenset(
    {"contradicted", "scale_mismatch", "sign_mismatch", "period_mismatch", "unit_mismatch"}
)
MAX_EVIDENCE = 3
UNKNOWN_SCALE = 1000  # in a money table without units, from here up
MAX_INPUTS = 20
_FACTORS = {3: "a thousand", 6: "a million", 9: "a billion"}


# ---------------------------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------------------------


class Figure(BaseModel):
    """A figure as stated, and where it is said to come from."""

    text: str = Field(
        description="The figure alone, as written: '$391.0 billion', '$391,035 million', "
        "'(1,234)', '12.5%', '$6.08 per share', '391.035 millones de dolares'."
    )
    entity: str | None = Field(
        default=None, description="Ticker or CIK. May be left out when filing_id is given."
    )
    concept: str | None = Field(
        default=None,
        description="Metric or XBRL concept ('revenue', 'us-gaap:Revenues'). With period, "
        "the figure is checked against XBRL.",
    )
    period: str | None = Field(
        default=None,
        description="FY2024, Q2 2024, 2024-09-28 (instant) or 2023-10-01..2024-09-28.",
    )
    filing_id: str | None = Field(
        default=None,
        description="'CIK:ACCESSION' of the filing the figure is quoted from (search_filings). "
        "The figure is then looked for in its text and tables.",
    )
    item: str | None = Field(
        default=None,
        description="Where in that filing to look: '7', 'MD&A', 'Part II Item 1A', 'EX-99.1'. "
        "Default: the whole primary document.",
    )


class DerivationInput(Figure):
    name: str = Field(
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="The name this input has in the expression: 'rev23'.",
    )


class Derivation(BaseModel):
    """A computed figure's calculation. Inputs are a list, not a mapping of names to figures:
    a list of objects is a JSON Schema every model and provider writes reliably (DECISIONS 036).
    A mapping `{name: figure}` is still accepted."""

    expression: str = Field(
        description="calculate() expression over the input names, e.g. 'pct_change(rev23, rev24)'."
    )
    inputs: list[DerivationInput] = Field(
        description="Each name in the expression, once, as a figure to tie out (not derived "
        "itself): [{name: 'rev23', text: '$383,285 million', entity: 'AAPL', concept: "
        "'revenue', period: 'FY2023'}, ...]."
    )

    @field_validator("inputs", mode="before")
    @classmethod
    def _mapping_to_list(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return [
            {**(fig.model_dump() if isinstance(fig, BaseModel) else fig), "name": name}
            for name, fig in value.items()
        ]


class Claim(Figure):
    lang: Lang = Field(
        default="en",
        description="Language the figure is written in. Decides whether '1,234' is 1234 (en) "
        "or 1.234 (es).",
    )
    derivation: Derivation | None = Field(
        default=None,
        description="For a computed figure (growth, margin, ratio): the calculation and its "
        "inputs. The figure is recomputed from the reported inputs.",
    )


class Evidence(BaseModel):
    kind: Literal["xbrl_fact", "filing_text", "filing_table", "calculation"]
    value: Decimal
    unit: str | None = None
    concept: str | None = None
    period: str | None = None
    form: str | None = None
    filed: date | None = None
    filing_id: str | None = None
    item: str | None = None
    table_id: str | None = None
    excerpt: str | None = None
    source_url: str | None = None  # the filing or document a person can open
    api_url: str | None = None  # SEC's JSON for the concept


class TieOutResult(BaseModel):
    text: str
    status: Status
    reason: Reason
    message: str
    value: Decimal | None = None  # the figure as read, in base units
    precision: Decimal | None = None  # half a unit of its last digit
    unit: str | None = None
    evidence: list[Evidence] = []
    inputs: dict[str, TieOutResult] = {}
    hints: list[str] = []


def _fmt(d: Decimal) -> str:
    """391035000000 → '391,035,000,000'; long fractions are cut to 6 places for reading."""
    exponent = d.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -6:
        d = round(d, 6)
    return f"{d:,f}"


def _verdict(
    q: Quantity | None,
    text: str,
    status: Status,
    reason: Reason,
    message: str,
    *,
    evidence: list[Evidence] | None = None,
    hints: list[str] | None = None,
    inputs: dict[str, TieOutResult] | None = None,
) -> TieOutResult:
    return TieOutResult(
        text=text,
        status=status,
        reason=reason,
        message=message,
        value=q.value if q else None,
        precision=q.half_unit if q else None,
        unit=q.unit if q else None,
        evidence=(evidence or [])[:MAX_EVIDENCE],
        inputs=inputs or {},
        hints=hints or [],
    )


# ---------------------------------------------------------------------------------------------
# Units and the matching rule
# ---------------------------------------------------------------------------------------------


def in_fact_unit(q: Quantity, fact_unit: str) -> tuple[Decimal, Decimal] | None:
    """The claim as (value, half unit) in an XBRL unit, or None when the units cannot agree."""
    unit = normalize_unit(fact_unit)
    if q.unit == "number":
        return q.value, q.half_unit
    if q.unit == "percent":
        return (q.value.scaleb(-2), q.half_unit.scaleb(-2)) if unit == "pure" else None
    if q.unit == "USD" and unit == "USD/shares":
        return q.value, q.half_unit  # "$6.08" said of earnings per share
    return (q.value, q.half_unit) if unit == q.unit else None


def units_agree(claim: str, printed: str) -> bool:
    """Can a figure printed in a filing (unit read from its text) back the claim?"""
    if "percent" in (claim, printed):
        return claim == printed
    if "number" in (claim, printed):
        return True
    money = {"USD", "USD/shares"}
    return claim == printed or (claim in money and printed in money)


def _scale_factor(value: Decimal, half: Decimal, reported: Decimal) -> int | None:
    """k such that the claim times 10**k agrees with the reported value (k = ±3, ±6, ±9)."""
    if reported == 0:
        return None
    for k in (3, 6, 9, -3, -6, -9):
        if abs(value.scaleb(k) - reported) <= half.scaleb(k):
            return k
    return None


def _period_text(fact: Fact, cal: FiscalCalendar) -> str:
    dates = f"{fact.start}..{fact.end}" if fact.start else f"as of {fact.end}"
    label = cal.label(fact)
    if label is None:
        return dates
    fy, fp = label
    return f"{'' if fp == 'FY' else fp + ' '}FY{fy} ({dates})"


def period_shape(start: date | None, end: date) -> str:
    """'instant', 'annual', 'quarter', or months for other spans (6- and 9-month YTD)."""
    if start is None:
        return "instant"
    days = (end - start).days + 1
    if days in ANNUAL_DAYS:
        return "annual"
    if days in QUARTER_DAYS:
        return "quarter"
    return f"{(days * 10 + 152) // 304} months"  # nearest whole month of 30.4 days


def _query_shape(query: PeriodQuery, instant: bool) -> str:
    if instant or query.kind is PeriodKind.INSTANT:
        return "instant"
    if query.kind is PeriodKind.RANGE and query.end is not None:
        return period_shape(query.start, query.end)
    return "annual" if query.kind is PeriodKind.FISCAL_YEAR else "quarter"


def _as_fact(rv: ReportedValue) -> Fact:
    return Fact(
        start=rv.start, end=rv.end, val=rv.value, accn=rv.accn, form=rv.form, filed=rv.filed
    )


# ---------------------------------------------------------------------------------------------
# Figures printed in a filing
# ---------------------------------------------------------------------------------------------

_PROSE_FIGURE_RE = re.compile(
    r"\$?\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:\s?%|\s(?:percent|thousand|million|billion|trillion)\b)?"
    r"(?:\sper\s(?:diluted\s|basic\s)?share\b)?",
    re.IGNORECASE,
)
_PER_SHARE_RE = re.compile(
    r"per[\s\-](?:basic |diluted |common )?share|earnings per|dividends", re.I
)
_EXCERPT_CHARS = 160


@dataclass(frozen=True)
class PrintedFigure:
    value: Decimal
    half_unit: Decimal
    unit: str
    block: int
    table_id: str | None
    excerpt: str


def _excerpt(text: str, start: int, end: int) -> str:
    left, right = max(0, start - _EXCERPT_CHARS), min(len(text), end + _EXCERPT_CHARS)
    return f"{'...' if left else ''}{text[left:right]}{'...' if right < len(text) else ''}"


def prose_figures(text: str, block: int) -> list[PrintedFigure]:
    out = []
    for m in _PROSE_FIGURE_RE.finditer(text):
        try:
            q = parse_quantity(m.group(0).strip(), "en")
        except QuantityError:
            continue
        excerpt = _excerpt(text, m.start(), m.end())
        out.append(PrintedFigure(q.value, q.half_unit, q.unit, block, None, excerpt))
    return out


def _money_of_unknown_scale(table: TableData) -> bool:
    """A table that states no units yet prints dollar amounts of 1,000 or more. Such tables
    are in thousands or millions, said somewhere the parser did not tie to them (Coca-Cola's
    derivatives table under its own footnotes), so their large numbers have no known scale."""
    return table.scale is None and any(
        "$" in cell and (value := parse_number(cell)) is not None and abs(value) >= UNKNOWN_SCALE
        for row in table.rows
        for cell in row[1:]
    )


def table_figures(table: TableData, block: int) -> list[PrintedFigure]:
    """Every number in a table, read at its printed precision and the table's scale.

    Statement tables say "(In millions, except per-share amounts)": rows about per-share
    amounts (by their label or the heading row above them) are read unscaled, and so are
    percentages. Everything else is read at the table's scale only, so "391,035" in a
    millions table never backs a claim of $391,035. In a money table whose scale is unknown,
    numbers of 1,000 or more back nothing: "$1,790" there may be $1,790 million.
    """
    out: list[PrintedFigure] = []
    unknown_scale = _money_of_unknown_scale(table)
    heading = ""
    for row in table.rows:
        label, cells = (row[0], row[1:]) if row else ("", [])
        numbers = [
            (cell, value)
            for cell in cells
            if cell.strip() not in DASHES and (value := parse_number(cell)) is not None
        ]
        if not numbers:
            heading = label
            continue
        per_share = _PER_SHARE_RE.search(f"{heading} {label}") is not None
        excerpt = f"[Table {table.table_id}] {table.caption or ''} | {' | '.join(row)}".strip()
        for cell, value in numbers:
            half = half_unit_of(value)
            if cell.rstrip(" )").endswith("%"):
                out.append(PrintedFigure(value, half, "percent", block, table.table_id, excerpt))
            elif table.scale is not None and not per_share:
                scaled, scaled_half = value * table.scale, half * table.scale
                out.append(
                    PrintedFigure(scaled, scaled_half, "number", block, table.table_id, excerpt)
                )
            elif unknown_scale and abs(value) >= UNKNOWN_SCALE:
                continue
            else:
                out.append(PrintedFigure(value, half, "number", block, table.table_id, excerpt))
    return out


def document_figures(doc: ParsedDocument, blocks: list[int]) -> list[PrintedFigure]:
    out: list[PrintedFigure] = []
    for i in blocks:
        block = doc.blocks[i]
        if block.kind == "table" and block.table_id:
            out.extend(table_figures(doc.tables[block.table_id], i))
        else:
            out.extend(prose_figures(block.text, i))
    return out


def _section_of(doc: ParsedDocument, block: int) -> str | None:
    for key, section in doc.sections.items():
        if any(start <= block < end for start, end in section.spans):
            return key
    return None


# ---------------------------------------------------------------------------------------------
# The checker
# ---------------------------------------------------------------------------------------------


def _nothing_to_check(q: Quantity, text: str) -> TieOutResult:
    return _verdict(
        q,
        text,
        "unverifiable",
        "no_evidence",
        "Nothing to check the figure against.",
        hints=[
            "Give a concept and period to check it against XBRL, or the filing_id (and item) "
            "it is quoted from."
        ],
    )


def _selected(fact: XbrlFactResult) -> ReportedValue | None:
    """The value get_xbrl_fact selected, in the same shape as its alternatives."""
    concept, unit, value, end = fact.concept, fact.unit, fact.value, fact.period_end
    accn, form, filed = fact.accn, fact.form, fact.filed
    if not fact.found or concept is None or unit is None or value is None or end is None:
        return None
    if accn is None or form is None or filed is None:
        return None
    return ReportedValue(
        concept=concept,
        unit=unit,
        value=value,
        start=fact.period_start,
        end=end,
        accn=accn,
        form=form,
        filed=filed,
    )


def _files_for(company: Company, cik: int) -> bool:
    """Did `company` (or the registrant it succeeded) file under `cik`?"""
    succession = SUCCESSIONS.get(company.cik)
    return cik == company.cik or (succession is not None and succession.predecessor_cik == cik)


@dataclass(frozen=True)
class _Comparison:
    """A figure and the XBRL value it is compared with."""

    company: Company
    concept: str
    text: str
    q: Quantity
    cal: FiscalCalendar
    primary: ReportedValue
    main: Evidence
    stated: str  # "AAPL reported 391,035,000,000 USD for us-gaap:... FY2024 (...)"


class TieOutChecker:
    """Checks claims against SEC data. Caches parsed documents: reuse one per session."""

    def __init__(self, api: EdgarApi, reader: SectionReader | None = None) -> None:
        self.api = api
        self.reader = reader or SectionReader(api)
        self._printed: dict[tuple[str, str | None], list[PrintedFigure]] = {}

    async def check(self, claim: Claim) -> TieOutResult:
        try:
            q = parse_quantity(claim.text, claim.lang)
        except QuantityError as err:
            return _verdict(
                None, claim.text, "unverifiable", "unparseable", str(err), hints=err.hints
            )
        if claim.derivation is not None:
            return await self._derived(claim, q, claim.derivation)
        return await self._figure(claim, q)

    # -- one figure ---------------------------------------------------------------------------

    async def _figure(self, fig: Figure, q: Quantity) -> TieOutResult:
        concept, period, filing_id = fig.concept, fig.period, fig.filing_id
        if not (concept and period) and not filing_id:
            return _nothing_to_check(q, fig.text)
        try:
            company = await self._company(fig)
            if filing_id and not _files_for(company, parse_filing_id(filing_id)[0]):
                return _verdict(
                    q,
                    fig.text,
                    "unverifiable",
                    "entity_mismatch",
                    f"Filing {filing_id} was not filed by {company.ticker} (CIK {company.cik}).",
                )
            return await self._sources(company, fig, q)
        except (NotFoundError, ValueError) as err:
            hints = err.hints if isinstance(err, NotFoundError) else []
            return _verdict(q, fig.text, "unverifiable", "invalid_claim", str(err), hints=hints)
        except SecNotFoundError as err:
            return _verdict(q, fig.text, "unverifiable", "no_evidence", f"SEC has no data: {err}")

    async def _sources(self, company: Company, fig: Figure, q: Quantity) -> TieOutResult:
        """XBRL first; the filing text only when XBRL neither verifies nor contradicts."""
        xbrl = None
        if fig.concept and fig.period:
            xbrl = await self._xbrl(company, fig.concept, fig.period, fig.text, q)
            if xbrl.status == "verified_xbrl" or xbrl.reason in DISAGREEMENTS:
                return xbrl
        if fig.filing_id:
            text = await self._text(fig.filing_id, fig.item, fig.text, q)
            if text.status == "found_in_text" or xbrl is None:
                return text
            note = f"{xbrl.message} It is not printed in the cited filing either."
            return xbrl.model_copy(update={"message": note})
        return xbrl or _nothing_to_check(q, fig.text)

    async def _company(self, fig: Figure) -> Company:
        if fig.entity:
            return await self.api.resolve(fig.entity)
        if fig.filing_id:
            return await self.api.resolve(str(parse_filing_id(fig.filing_id)[0]))
        msg = "name the entity (ticker or CIK) or the filing the figure comes from"
        raise NotFoundError(msg)

    async def _calendar(self, cik: int) -> FiscalCalendar:
        return FiscalCalendar.of(await self.api.company_facts(cik))

    def _fact_evidence(self, cik: int, rv: ReportedValue, cal: FiscalCalendar) -> Evidence:
        taxonomy, tag = rv.concept.split(":", 1)
        return Evidence(
            kind="xbrl_fact",
            value=rv.value,
            unit=rv.unit,
            concept=rv.concept,
            period=_period_text(_as_fact(rv), cal),
            form=rv.form,
            filed=rv.filed,
            filing_id=f"{cik}:{rv.accn}",
            source_url=(
                f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                f"{accession_nodash(rv.accn)}/{rv.accn}-index.htm"
            ),
            api_url=concept_url(cik, taxonomy, tag),
        )

    async def _xbrl(
        self, company: Company, concept: str, period: str, text: str, q: Quantity
    ) -> TieOutResult:
        fact = await get_xbrl_fact(self.api, str(company.cik), concept, period)
        cal = await self._calendar(company.cik)
        primary = _selected(fact)
        if primary is None:
            return await self._missing(company, concept, fact, q, cal)
        main = self._fact_evidence(company.cik, primary, cal)
        c = _Comparison(
            company=company,
            concept=concept,
            text=text,
            q=q,
            cal=cal,
            primary=primary,
            main=main,
            stated=(
                f"{company.ticker} reported {_fmt(primary.value)} {primary.unit} for "
                f"{primary.concept} {main.period} ({primary.form} filed {primary.filed})"
            ),
        )
        comparable = [
            (rv, cv)
            for rv in (primary, *fact.alternatives)
            if (cv := in_fact_unit(q, rv.unit)) is not None
        ]
        if not comparable:
            msg = f"The figure is in {q.unit}, but {primary.concept} is reported in {primary.unit}."
            return _verdict(q, text, "unverifiable", "unit_mismatch", msg, evidence=[main])
        for rv, (value, half) in comparable:
            if abs(value - rv.value) > half:
                continue
            if rv is primary:
                msg = f"{c.stated}; the figure agrees at its precision (within {_fmt(half)})."
                return _verdict(q, text, "verified_xbrl", "match", msg, evidence=[main])
            alt = self._fact_evidence(company.cik, rv, cal)
            msg = (
                f"The figure agrees with {rv.concept} = {_fmt(rv.value)}, as reported in the "
                f"{rv.form} filed {rv.filed}. The value selected for this period is "
                f"{_fmt(primary.value)} ({fact.selection})."
            )
            return _verdict(
                q, text, "verified_xbrl", "matches_alternative", msg, evidence=[alt, main]
            )
        rv, (value, half) = comparable[0]
        return await self._disagreement(c, rv.value, value, half)

    async def _missing(
        self, company: Company, concept: str, fact: XbrlFactResult, q: Quantity, cal: FiscalCalendar
    ) -> TieOutResult:
        """No value for the period: does the figure belong to another one of the same shape?"""
        facts = await self.api.company_facts(company.cik)
        present = [c for c in map(facts.get, resolve_concepts(concept)[0]) if c is not None]
        instant = any(is_instant_concept(c) for c in present)
        shape = _query_shape(parse_period(fact.requested_period), instant)
        other = await self._other_periods(company.cik, concept, q, cal, shape=shape, exclude=None)
        if other:
            return _verdict(
                q,
                q.text,
                "unverifiable",
                "period_mismatch",
                f"{company.ticker} reported no {concept} value for {fact.requested_period}; the "
                f"figure matches {other[0].period} instead.",
                evidence=other,
            )
        return _verdict(
            q,
            q.text,
            "unverifiable",
            "no_evidence",
            fact.message or f"No {concept} value for {fact.requested_period}.",
            hints=fact.hints,
        )

    async def _disagreement(
        self, c: _Comparison, reported: Decimal, value: Decimal, half: Decimal
    ) -> TieOutResult:
        """Name the most likely mistake behind a figure that disagrees with XBRL."""
        reads = f"the figure reads {_fmt(value)} (within {_fmt(half)})"
        k = _scale_factor(value, half, reported)
        if k is not None:
            size = "smaller" if k > 0 else "larger"
            return _verdict(
                c.q,
                c.text,
                "unverifiable",
                "scale_mismatch",
                f"{c.stated}; {reads}, {_FACTORS[abs(k)]} times {size}.",
                evidence=[c.main],
                hints=["Check thousands, millions and billions: statement tables are scaled."],
            )
        if reported != 0 and abs(-value - reported) <= half:
            return _verdict(
                c.q,
                c.text,
                "unverifiable",
                "sign_mismatch",
                f"{c.stated}; {reads}, with the opposite sign.",
                evidence=[c.main],
                hints=[
                    "A loss or an outflow is negative: write '-$1.2 billion' or '($1.2 billion)'."
                ],
            )
        exclude = (c.primary.start, c.primary.end)
        shape = period_shape(*exclude)
        other = await self._other_periods(
            c.company.cik, c.concept, c.q, c.cal, shape=shape, exclude=exclude
        )
        if other:
            return _verdict(
                c.q,
                c.text,
                "unverifiable",
                "period_mismatch",
                f"{c.stated}; the figure matches {other[0].period} instead.",
                evidence=[*other, c.main],
            )
        msg = f"{c.stated}; {reads}."
        return _verdict(c.q, c.text, "unverifiable", "contradicted", msg, evidence=[c.main])

    async def _other_periods(
        self,
        cik: int,
        concept: str,
        q: Quantity,
        cal: FiscalCalendar,
        *,
        shape: str,
        exclude: tuple[date | None, date] | None,
    ) -> list[Evidence]:
        """Values of the same concept, for other periods of the same shape (annual for annual,
        quarter for quarter, instant for instant), that agree with the figure."""
        facts = await self.api.company_facts(cik)
        best: dict[tuple[date | None, date], ReportedValue] = {}
        for qname in resolve_concepts(concept)[0]:
            found = facts.get(qname)
            for unit, unit_facts in (found.units if found else {}).items():
                claim = in_fact_unit(q, unit)
                if claim is None:
                    continue
                value, half = claim
                for f in unit_facts:
                    key = (f.start, f.end)
                    if key == exclude or abs(value - f.val) > half:
                        continue
                    if period_shape(f.start, f.end) != shape:
                        continue
                    current = best.get(key)
                    rank = (is_periodic(f.form), f.filed)
                    if current is None or rank > (is_periodic(current.form), current.filed):
                        best[key] = ReportedValue.of(qname, unit, f)
        latest = sorted(best.values(), key=lambda rv: rv.end, reverse=True)
        return [self._fact_evidence(cik, rv, cal) for rv in latest[:MAX_EVIDENCE]]

    async def _text(self, filing_id: str, item: str | None, text: str, q: Quantity) -> TieOutResult:
        located = await self.reader.locate(filing_id, item)
        cache_key = (located.url, located.key)
        if cache_key not in self._printed:
            self._printed[cache_key] = document_figures(located.doc, located.block_indexes())
        hits = [
            f
            for f in self._printed[cache_key]
            if units_agree(q.unit, f.unit)
            and abs(q.value - f.value) <= q.half_unit
            and f.half_unit <= q.half_unit
        ]
        filing = located.filing
        where = f"the {filing.form} {filing.filing_id}"
        where += f" ({located.label or 'item ' + located.key})" if located.key else ""
        if not hits:
            return _verdict(
                q,
                text,
                "unverifiable",
                "no_evidence",
                f"The figure is not printed in {where} at its precision.",
                hints=[
                    "The text check matches numbers as printed (scaled by their table's units). "
                    "Cite the item that prints the figure, or check a concept and period."
                ],
            )
        evidence = [
            Evidence(
                kind="filing_table" if f.table_id else "filing_text",
                value=f.value,
                unit=None if f.unit == "number" else f.unit,
                form=filing.form,
                filed=filing.filing_date,
                filing_id=filing.filing_id,
                item=located.label or located.key or _section_of(located.doc, f.block),
                table_id=f.table_id,
                excerpt=f.excerpt,
                source_url=located.url,
            )
            for f in hits
        ]
        return _verdict(
            q,
            text,
            "found_in_text",
            "text_match",
            f"Printed in {where}; no XBRL value was checked or found for it.",
            evidence=evidence,
        )

    # -- derived figures ----------------------------------------------------------------------

    async def _derived(self, claim: Claim, q: Quantity, d: Derivation) -> TieOutResult:
        def invalid(message: str, hints: list[str] | None = None) -> TieOutResult:
            return _verdict(
                q, claim.text, "unverifiable", "invalid_claim", message, hints=hints, inputs=inputs
            )

        inputs: dict[str, TieOutResult] = {}
        if not d.inputs or len(d.inputs) > MAX_INPUTS:
            return invalid(f"a derivation needs 1 to {MAX_INPUTS} inputs, got {len(d.inputs)}")
        names = [fig.name for fig in d.inputs]
        if len(set(names)) < len(names):
            repeated = sorted({n for n in names if names.count(n) > 1})
            return invalid(f"each input name once; repeated: {', '.join(repeated)}")
        for fig in d.inputs:
            name = fig.name
            try:
                iq = parse_quantity(fig.text, claim.lang)
            except QuantityError as err:
                inputs[name] = _verdict(
                    None, fig.text, "unverifiable", "unparseable", str(err), hints=err.hints
                )
                continue
            inputs[name] = await self._figure(fig, iq)

        failed = [name for name, r in inputs.items() if r.status == "unverifiable"]
        if failed:
            return _verdict(
                q,
                claim.text,
                "unverifiable",
                "input_unverifiable",
                f"Not backed: {', '.join(failed)}. A figure computed from them is not either.",
                inputs=inputs,
            )
        reported = {name: _evidence_value(r) for name, r in inputs.items()}
        try:
            result = calculate(d.expression, reported)
        except CalcError as err:
            return invalid(f"cannot recompute {d.expression!r}: {err}", err.hints)

        status = min((r.status for r in inputs.values()), key=STRENGTH.__getitem__)
        shown = ", ".join(f"{name} = {_fmt(v)}" for name, v in reported.items())
        evidence = [
            Evidence(kind="calculation", value=result.value, excerpt=f"{d.expression}; {shown}")
        ]
        if q.agrees_with(result.value):
            return _verdict(
                q,
                claim.text,
                status,
                "match",
                f"Recomputed from the reported inputs: {_fmt(result.value)}; the figure agrees "
                f"at its precision (within {_fmt(q.half_unit)}).",
                evidence=evidence,
                inputs=inputs,
            )
        return _verdict(
            q,
            claim.text,
            "unverifiable",
            "calc_mismatch",
            f"Recomputed from the reported inputs: {_fmt(result.value)}; the figure reads "
            f"{_fmt(q.value)} (within {_fmt(q.half_unit)}).",
            evidence=evidence,
            hints=_calc_hints(q, result.value, d.expression, inputs),
            inputs=inputs,
        )


def _evidence_value(result: TieOutResult) -> Decimal:
    """The value the evidence holds, in the unit the figure was written in."""
    first = result.evidence[0]
    if result.unit == "percent" and first.unit == "pure":
        return first.value.scaleb(2)
    return first.value


def _rescale_and_sign_hints(q: Quantity, recomputed: Decimal) -> list[str]:
    """The two slips that keep a right amount from tying out to its own derivation: the
    expression rescales full amounts ("/ 1000000" to write millions), or the figure states a
    decrease as a magnitude while the expression subtracts the earlier value from the later."""
    if q.unit not in ("USD", "number") or recomputed == 0:
        return []
    matches = [
        (sign, k)
        for sign in (1, -1)
        for k in (0, 3, 6, 9)
        if (sign, k) != (1, 0) and q.agrees_with(sign * recomputed.scaleb(k))
    ]
    if not matches:
        return []
    sign, k = matches[0]
    hints = []
    if k:
        hints.append(
            "The expression rescales the amount: inputs are read as full amounts (dollars), and "
            f"the figure is the result times 1{'0' * k}. Drop the division; the figure's text "
            "('$14,154 million') carries its scale."
        )
    if sign < 0:
        hints.append(
            "The expression gives the opposite sign. A decrease stated as a positive amount is "
            "the earlier value minus the later one (a - b); or write the figure negative."
        )
    return hints


def _calc_hints(
    q: Quantity, recomputed: Decimal, expression: str, inputs: dict[str, TieOutResult]
) -> list[str]:
    hints = []
    if q.agrees_with(recomputed.scaleb(2)):
        hints.append(
            "The expression gives a ratio and the figure is a percentage: multiply by 100."
        )
    hints += _rescale_and_sign_hints(q, recomputed)
    stated = {name: r.value for name, r in inputs.items() if r.value is not None}
    if len(stated) == len(inputs):
        try:
            on_stated = calculate(expression, stated).value
        except CalcError:
            return hints
        if q.agrees_with(on_stated):
            hints.append(
                f"The figure matches the calculation on the inputs as written ({_fmt(on_stated)}),"
                " which are rounded: compute from the reported values and state the result at a"
                " precision they support."
            )
    return hints
