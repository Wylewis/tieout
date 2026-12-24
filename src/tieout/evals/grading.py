"""Grading answers: right or wrong, abstentions, and figures that come from nowhere.

TieOut-XBRL answers are graded by code. The answer's value is its key figure (or, if none is
marked key, any figure it declares, or else a number written in its prose), read with
`parse_quantity`. It is right when it is within half a unit of the precision the question asks
for ($0.5 million for "USD millions", 0.05 for "one decimal place") of the exact gold value,
in the gold's unit. A decrease written as a positive number next to a word such as "declined"
counts as negative. `close` records the looser test of 1%.

A figure is *fabricated* when it matches, at the precision it is written, no value the
question's companies ever reported in XBRL (any concept, period or unit), no number printed in
a filing of theirs that the answer cites, nor the gold answer, its inputs, or a difference,
ratio or percentage change between two of those inputs or between two amounts the answer
states (or cites as inputs) that are themselves reported or printed. A growth rate computed
right from the wrong year's values is wrong, but not fabricated. The test is lenient (any
reported value grounds a figure, and a printed number grounds it at any scale: the oracle reads
digits, not units), so the rate is a lower bound. It uses no part of TieOut's verifier,
calculator or filing parser.

FinanceBench answers are free text. Those whose reference answer is a single number are graded
by code, within 1% (or half a unit of the reference's last digit); the rest by a model judge.
"""

from __future__ import annotations

import bisect
import html
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal, TypedDict

from pydantic import BaseModel, Field

from tieout.agent.schema import PLACEHOLDER_RE, Answer
from tieout.agent.verifier import undeclared_figures, used_figures
from tieout.evals.xbrl_set import Gold, XbrlItem
from tieout.sec.models import CompanyFacts
from tieout.verify.quantity import Lang, Quantity, QuantityError, Unit, parse_quantity
from tieout.verify.tieout import Status

Outcome = Literal[
    "right",  # answered, and right
    "wrong",  # answered, and wrong
    "abstained",  # rightly declined: the question has no answer in the filings
    "false_abstention",  # declined a question that has an answer
    "answered_unanswerable",  # gave an answer where it should have declined
    "error",  # the run stopped: budget, model or tool failure
]
GradedBy = Literal["exact", "judge", "abstention", "none"]

_I_ACUTE = "\N{LATIN SMALL LETTER I WITH ACUTE}"
DECREASE_RE = re.compile(
    r"\b(?:decreas|declin|fell|fall|drop|down|lower|shr[ai]nk|contract|reduc|negative"
    rf"|disminu|ca(?:y|{_I_ACUTE})|baj|descen|contraj|retroced|negativ)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AnswerFigure:
    text: str
    quantity: Quantity | None  # None: not readable as one figure
    key: bool
    declared: bool  # declared apart (a placeholder), not written into the prose


class Grade(BaseModel):
    outcome: Outcome
    correct: bool
    close: bool  # within 1% of the gold (answered items), else equal to `correct`
    value: Decimal | None = None  # the answer's value that was compared
    figures: int = 0  # declared figures the answer uses
    undeclared: int = 0  # numbers written into the prose
    readable: int = 0  # figures of either kind read as one quantity: the oracle checks these
    fabricated: int | None = None  # TieOut-XBRL only
    backed: int | None = None  # declared figures their own citation backs (tie-out audit)
    graded_by: GradedBy = "none"
    note: str = ""


def _parse(text: str, lang: Lang) -> Quantity | None:
    try:
        return parse_quantity(text, lang)
    except QuantityError:
        return None


def cited_inputs(answer: Answer) -> list[Quantity]:
    """The inputs the answer's computed figures declare, read as quantities."""
    draft = answer.draft
    if draft is None or draft.abstain:
        return []
    used, _ = used_figures(draft)
    texts = [i.text for f in used if f.derivation is not None for i in f.derivation.inputs]
    return [q for t in texts if (q := _parse(t, "en")) is not None]


def answer_figures(answer: Answer) -> list[AnswerFigure]:
    """The declared figures the answer uses (English number format), then prose numbers.

    None when the answer declines, also when the verifier made it decline: the draft it held
    back shows the reader no figure (decision 053)."""
    draft = answer.draft
    if draft is None or draft.abstain or answer.abstained:
        return []
    used, _ = used_figures(draft)
    out = [AnswerFigure(f.text, _parse(f.text, "en"), f.key, declared=True) for f in used]
    for _, _, text in undeclared_figures(draft.answer):
        out.append(AnswerFigure(text, _parse(text, answer.lang), key=False, declared=False))
    return out


def readings(f: AnswerFigure) -> list[Quantity]:
    """What a figure may say. A number typed into the prose of a Spanish answer may be in either
    format ("$77,267 million"): the oracle calls it fabricated only if no reading is grounded."""
    if f.quantity is None:
        return []
    other = None if f.declared else _parse(f.text, "en")
    return [f.quantity] if other is None or other == f.quantity else [f.quantity, other]


def candidates(figures: Sequence[AnswerFigure]) -> list[Quantity]:
    """What the answer offers as its answer: key figures, else declared ones, else prose."""
    keys = [f for f in figures if f.key and f.declared]
    pool = keys or [f for f in figures if f.declared] or list(figures)
    return [f.quantity for f in pool if f.quantity is not None]


def _unit_ok(unit: Unit, gold: str) -> bool:
    return unit == gold or (gold == "USD/shares" and unit == "USD")


def prose(answer: Answer) -> str:
    return PLACEHOLDER_RE.sub(" ", answer.draft.answer) if answer.draft else answer.text


def match_gold(qs: Sequence[Quantity], gold: Gold, text: str) -> tuple[bool, bool, Decimal | None]:
    """(right, within 1%, the value compared) for the best of the candidate figures."""
    decrease = bool(DECREASE_RE.search(text))
    scored = []
    for q in qs:
        if not _unit_ok(q.unit, gold.unit):
            continue
        value = q.value
        if gold.value < 0 < value and decrease:
            value = -value  # "declined 3.2%" with the figure "3.2%"
        off = abs(value - gold.value)
        scored.append((-off, value))
    if not scored:
        return False, False, None
    neg_off, value = max(scored)
    off = -neg_off
    return off <= gold.tolerance, off <= max(gold.tolerance, abs(gold.value) / 100), value


def backed_count(statuses: Iterable[Status | None]) -> int:
    return sum(s in ("verified_xbrl", "found_in_text") for s in statuses)


class _Counts(TypedDict):
    figures: int
    undeclared: int
    readable: int
    backed: int | None


def _base(answer: Answer, statuses: Sequence[Status | None] | None) -> _Counts:
    figures = answer_figures(answer)
    return {
        "figures": sum(f.declared for f in figures),
        "undeclared": sum(not f.declared for f in figures),
        "readable": sum(f.quantity is not None for f in figures),
        "backed": backed_count(statuses) if statuses is not None else None,
    }


def grade_abstention(answerable: bool, answer: Answer) -> Grade | None:
    """The grade when the item or the answer is about declining; None when both answered."""
    if answer.error is not None and not answer.abstained:
        return Grade(outcome="error", correct=False, close=False, note=answer.error[:200])
    if not answerable:
        ok = answer.abstained
        outcome: Outcome = "abstained" if ok else "answered_unanswerable"
        return Grade(outcome=outcome, correct=ok, close=ok, graded_by="abstention")
    if answer.abstained:
        return Grade(outcome="false_abstention", correct=False, close=False, graded_by="abstention")
    return None


def grade_xbrl(
    item: XbrlItem,
    answer: Answer,
    oracle: Oracle,
    statuses: Sequence[Status | None] | None = None,
    printed: Sequence[Printed] = (),
) -> Grade:
    """`printed`: the numbers of the filings the answer cites (see `cited_documents`)."""
    figures = answer_figures(answer)
    stated = [q for f in figures for q in readings(f)] + cited_inputs(answer)
    from_answer = pairwise([q for q in stated if oracle.grounded(q, item, printed=printed)])
    fabricated = sum(
        bool(qs := readings(f))
        and not any(oracle.grounded(q, item, from_answer, printed) for q in qs)
        for f in figures
    )
    early = grade_abstention(item.answerable, answer)
    if early is not None:
        return early.model_copy(update={**_base(answer, statuses), "fabricated": fabricated})
    if item.gold is None:  # an answerable item always has one
        msg = f"{item.id} is answerable but has no gold answer"
        raise ValueError(msg)
    right, close, value = match_gold(candidates(figures), item.gold, prose(answer))
    return Grade(
        outcome="right" if right else "wrong",
        correct=right,
        close=close,
        value=value,
        fabricated=fabricated,
        graded_by="exact",
        **_base(answer, statuses),
    )


# --------------------------------------------------------------------------------------------
# The fabricated-figure oracle
# --------------------------------------------------------------------------------------------


def _within(sorted_abs: Sequence[Decimal], q: Quantity) -> bool:
    lo = bisect.bisect_left(sorted_abs, abs(q.value) - q.half_unit)
    return lo < len(sorted_abs) and sorted_abs[lo] <= abs(q.value) + q.half_unit


Pools = dict[str, list[Decimal]]


def pairwise(quantities: Sequence[Quantity]) -> Pools:
    """Differences, ratios and percentage changes between amounts of the same unit."""
    out: Pools = {"USD": [], "USD/shares": [], "percent": [], "number": []}
    by_unit: dict[str, list[Decimal]] = {}
    for q in quantities:
        if q.unit in {"USD", "USD/shares"}:
            by_unit.setdefault(q.unit, []).append(q.value)
    with localcontext() as ctx:
        ctx.prec = 30
        for unit, values in by_unit.items():
            for i, a in enumerate(values):
                for j, b in enumerate(values):
                    if i == j:
                        continue
                    out[unit].append(b - a)
                    if a != 0:
                        out["number"].append(b / a)
                        out["percent"] += [(b - a) / abs(a) * 100, b / a * 100]
    return out


def derived_values(gold: Gold) -> Pools:
    """Gold, inputs, and differences, ratios and percentage changes between the inputs."""
    inputs = [
        Quantity(
            text=str(i.value),
            value=i.value,
            unit="USD/shares" if i.metric == "eps_diluted" else "USD",
            half_unit=Decimal(0),
        )
        for i in gold.inputs
    ]
    out = pairwise(inputs)
    out[gold.unit].append(gold.value)
    for q in inputs:
        out[q.unit].append(q.value)
    return out


# A figure's unit -> the XBRL units (and derived pools) that can ground it
_POOLS: dict[str, tuple[str, ...]] = {
    "USD": ("USD", "USD/shares"),
    "USD/shares": ("USD/shares", "USD"),
    "percent": ("percent",),
    "number": ("pure", "number"),
    "shares": ("shares",),
}


class Oracle:
    """Every value the eval's companies reported in XBRL, by unit, for grounding figures."""

    def __init__(self, facts: dict[str, CompanyFacts]) -> None:
        self._values: dict[str, dict[str, list[Decimal]]] = {}
        for ticker, cf in facts.items():
            by_unit: dict[str, set[Decimal]] = {}
            for concept in cf.concepts.values():
                for unit, entries in concept.units.items():
                    by_unit.setdefault(unit, set()).update(abs(e.val) for e in entries)
            pure = by_unit.get("pure", set())
            by_unit["percent"] = {v * 100 for v in pure}
            self._values[ticker] = {u: sorted(vs) for u, vs in by_unit.items()}

    def grounded(
        self,
        q: Quantity,
        item: XbrlItem,
        derived: Pools | None = None,
        printed: Sequence[Printed] = (),
    ) -> bool:
        """Reported by the item's companies, printed in a filing the answer cites, or derived
        from the gold's inputs or `derived`."""
        units = _POOLS.get(q.unit, (q.unit,))
        for ticker in item.tickers:
            reported = self._values.get(ticker, {})
            if any(_within(reported.get(u, []), q) for u in units):
                return True
        if any(p.holds(q) for p in printed):
            return True
        pools: list[Pools] = [derived or {}]
        if item.gold is not None:
            pools.append(derived_values(item.gold))
        return any(
            _within(sorted(abs(v) for v in pool.get(u, [])), q)
            for pool in pools
            for u in (*units, q.unit)
        )


# Numbers printed in a filing, read without TieOut's parser: tags stripped, digits matched.
_TAG_RE = re.compile(r"<[^>]*>")
_PRINTED_RE = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w]|[.,]\d)")
_PRINT_SCALES = (0, 3, 6, 9)  # printed in units, thousands, millions or billions
_EXHIBIT_RE = re.compile(r"^\s*ex(?:hibit)?[\s\-]*(\d+(?:\.\d+)?)\s*$", re.IGNORECASE)


class Printed:
    """The numbers printed in one filing document, each with the precision it is printed at,
    read at every scale a table may state (the oracle does not read units)."""

    def __init__(self, numbers: Iterable[tuple[Decimal, Decimal]]) -> None:
        entries = sorted(
            (value.scaleb(k), half.scaleb(k)) for value, half in numbers for k in _PRINT_SCALES
        )
        self._values = [v for v, _ in entries]
        self._halves = [h for _, h in entries]

    @classmethod
    def from_html(cls, raw: bytes) -> Printed:
        text = html.unescape(_TAG_RE.sub(" ", raw.decode("utf-8", errors="replace")))
        numbers = set()
        for m in _PRINTED_RE.finditer(text):
            whole, decimals = m.group(1).replace(",", ""), m.group(2) or ""
            numbers.add((Decimal(f"{whole}.{decimals}" if decimals else whole), len(decimals)))
        return cls((value, Decimal(5).scaleb(-places - 1)) for value, places in numbers)

    def holds(self, q: Quantity) -> bool:
        """A number printed at least as precisely as `q`, within half a unit of its last digit."""
        lo = bisect.bisect_left(self._values, abs(q.value) - q.half_unit)
        hi = bisect.bisect_right(self._values, abs(q.value) + q.half_unit)
        return any(h <= q.half_unit for h in self._halves[lo:hi])


def cited_documents(answer: Answer) -> list[tuple[str, str | None]]:
    """(filing_id, exhibit or None for the primary document) for every filing the figures the
    answer uses cite, their derivation inputs included."""
    draft = answer.draft
    if draft is None or draft.abstain:
        return []
    used, _ = used_figures(draft)
    sources = [s for f in used for s in (f, *(f.derivation.inputs if f.derivation else []))]
    out: list[tuple[str, str | None]] = []
    for s in sources:
        if not s.filing_id:
            continue
        m = _EXHIBIT_RE.match(s.item or "")
        exhibit = f"EX-{m.group(1)}" if m else None
        if (s.filing_id, exhibit) not in out:
            out.append((s.filing_id, exhibit))
    return out


# --------------------------------------------------------------------------------------------
# FinanceBench
# --------------------------------------------------------------------------------------------

_PURE_NUMBER = re.compile(
    r"^\s*(?P<neg>-)?\s*\$?\s*(?P<num>-?(?:\d[\d,]*(?:\.\d+)?|\.\d+))\s*(?P<pct>%)?\s*$"
)
_SCALES = (
    (re.compile(r"\bbillions?\b", re.IGNORECASE), Decimal(10) ** 9),
    (re.compile(r"\bmillions?\b", re.IGNORECASE), Decimal(10) ** 6),
    (re.compile(r"\bthousands?\b", re.IGNORECASE), Decimal(10) ** 3),
)
_PERCENT_RE = re.compile(r"\bpercent(?:age)?s?\b|%", re.IGNORECASE)


class NumericReference(BaseModel):
    value: Decimal
    unit: Literal["USD", "percent", "number"]
    scale: Decimal  # USD per unit of the reference: 1e6 when the question asks for millions
    tolerance: Decimal


def numeric_reference(question: str, reference: str) -> NumericReference | None:
    """The reference answer as a number, when it is one number and the question says its unit."""
    m = _PURE_NUMBER.match(reference)
    if m is None:
        return None
    number = m.group("num").replace(",", "")
    value = Decimal(number) * (-1 if m.group("neg") else 1)
    places = len(number.split(".")[1]) if "." in number else 0
    half = Decimal(5).scaleb(-places - 1)
    tolerance = max(half, abs(value) / 100)
    if m.group("pct") or _PERCENT_RE.search(question):
        return NumericReference(value=value, unit="percent", scale=Decimal(1), tolerance=tolerance)
    for pattern, scale in _SCALES:
        if pattern.search(question):
            return NumericReference(value=value, unit="USD", scale=scale, tolerance=tolerance)
    if "$" in reference or re.search(r"\bUSD\b", question):
        return NumericReference(value=value, unit="USD", scale=Decimal(1), tolerance=tolerance)
    return NumericReference(value=value, unit="number", scale=Decimal(1), tolerance=tolerance)


def match_reference(qs: Sequence[Quantity], ref: NumericReference) -> tuple[bool, Decimal | None]:
    best: Decimal | None = None
    for q in qs:
        if q.unit != ref.unit and not (ref.unit == "USD" and q.unit == "USD/shares"):
            continue
        value = q.value / ref.scale if q.unit == "USD" else q.value
        if best is None or abs(value - ref.value) < abs(best - ref.value):
            best = value
    if best is None:
        return False, None
    return abs(best - ref.value) <= ref.tolerance, best


class Verdict(BaseModel):
    correct: bool = Field(description="True if the candidate answer is right.")
    reason: str = Field(description="One sentence: what matches or what is wrong.")


JUDGE_INSTRUCTIONS = """\
You grade answers to questions about public companies' SEC filings against a reference answer
written by financial analysts.

The candidate is correct when it gives the facts the reference gives and does not contradict
it. Numbers may differ by rounding at the reference's precision, or by up to 1%. Extra detail is
fine unless it contradicts the reference. A candidate that declines to answer, or answers a
different question, is incorrect. Judge only against the reference; do not use what you know
about the company.
"""


def judge_prompt(question: str, reference: str, candidate: str) -> str:
    return (
        f"Question:\n{question}\n\nReference answer:\n{reference}\n\n"
        f"Candidate answer:\n{candidate}\n\nIs the candidate correct?"
    )


def grade_financebench(
    question: str,
    reference: str,
    answer: Answer,
    statuses: Sequence[Status | None] | None = None,
    verdict: Verdict | None = None,
) -> Grade:
    """By code when the reference is one number with a unit; else by the judge's `verdict`."""
    early = grade_abstention(True, answer)
    if early is not None:
        return early.model_copy(update=_base(answer, statuses))
    ref = numeric_reference(question, reference)
    if ref is not None:
        right, value = match_reference(candidates(answer_figures(answer)), ref)
        outcome: Outcome = "right" if right else "wrong"
        return Grade(
            outcome=outcome,
            correct=right,
            close=right,
            value=value,
            graded_by="exact",
            **_base(answer, statuses),
        )
    if verdict is None:
        msg = "a FinanceBench answer without a numeric reference needs the judge's verdict"
        raise ValueError(msg)
    outcome = "right" if verdict.correct else "wrong"
    return Grade(
        outcome=outcome,
        correct=verdict.correct,
        close=verdict.correct,
        graded_by="judge",
        note=verdict.reason[:300],
        **_base(answer, statuses),
    )
