"""Adversarial tie-out set: true figures and altered ones, built from values companies reported.

Each base is an XBRL value a company reported for a metric and fiscal period. It is written the
way an answer would write it (English and Spanish; exact millions and rounded billions), then
altered the ways a model gets numbers wrong:

    kind            alteration                                    the verifier should answer
    true            none                                          verified_xbrl
    plus_1pct       value x 1.01                                  contradicted
    minus_1pct      value x 0.99                                  contradicted
    tick_up/_down   one unit of the last digit shown              contradicted
    scale_up/_down  x 1,000 / / 1,000                             scale_mismatch
    sign_flip       negated                                       sign_mismatch
    wrong_year      the value of the other fiscal year            period_mismatch
    other_company   another company's value, same metric/period   contradicted
    es_billon       Spanish "billones" (10^12) for "mil millones" scale_mismatch

An alteration whose display still agrees with a value reported for that concept and period is
dropped: at the precision shown it is not wrong. Agreement is computed here from the display
(value and half a unit of its last digit), independently of the parser under test.

A second set cites a filing instead of a concept, as an answer quoting a 10-K would. Its bases
are the values that 10-K reports in its own XBRL, so its statements print them: the true figures
(to measure recall of the text check), the same alterations (to measure how often a wrong figure
is printed somewhere by coincidence), and wrong-year figures that cite both a concept and the
filing, which must never come back `found_in_text`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from tieout.filings.search import search_filings
from tieout.sec.edgar import EdgarApi
from tieout.verify.quantity import Lang
from tieout.verify.tieout import Claim, TieOutChecker, TieOutResult
from tieout.xbrl.facts import get_xbrl_fact

TICKERS = ("AAPL", "MSFT", "WMT", "TGT", "KO", "JPM", "NVDA", "JNJ", "AMZN", "34088")
METRICS = ("revenue", "net_income", "total_assets", "eps_diluted", "operating_cash_flow")
PERIODS = ("FY2023", "FY2024")
DOCUMENTS = ("AAPL", "KO", "WMT")  # companies whose latest 10-K is in the offline fixtures
TEXT_PERIODS = ("FY2024", "FY2025")  # years those 10-Ks print

EXPECTED = {
    "true": "verified_xbrl",
    "plus_1pct": "contradicted",
    "minus_1pct": "contradicted",
    "tick_up": "contradicted",
    "tick_down": "contradicted",
    "scale_up": "scale_mismatch",
    "scale_down": "scale_mismatch",
    "sign_flip": "sign_mismatch",
    "wrong_year": "period_mismatch",
    "other_company": "contradicted",
    "es_billon": "scale_mismatch",
    # citing a filing instead of a concept
    "text_true": "found_in_text",
    "text_plus_1pct": "no_evidence",
    "text_scale_up": "no_evidence",
    "text_scale_dropped": "no_evidence",
    "text_wrong_year_cited": "period_mismatch",
}

_O = "\N{LATIN SMALL LETTER O WITH ACUTE}"
_WORDS: dict[Lang, dict[int, str]] = {
    "en": {0: "", 3: " thousand", 6: " million", 9: " billion", 12: " trillion"},
    "es": {
        0: f" d{_O}lares",
        3: f" mil d{_O}lares",
        6: f" millones de d{_O}lares",
        9: f" mil millones de d{_O}lares",
        12: f" billones de d{_O}lares",
    },
}


@dataclass(frozen=True)
class Style:
    """How a figure is written: '$391,035 million' is Style(6, 0, 'en')."""

    exponent: int
    places: int
    lang: Lang

    def shown(self, value: Decimal) -> Decimal:
        """The value the display stands for, after rounding to the digits shown."""
        q = Decimal(1).scaleb(-self.places)
        return (
            value.scaleb(-self.exponent).quantize(q, rounding=ROUND_HALF_UP).scaleb(self.exponent)
        )

    def half_unit(self) -> Decimal:
        return Decimal(5).scaleb(self.exponent - self.places - 1)

    def agrees(self, value: Decimal, reported: tuple[Decimal, ...]) -> bool:
        shown = self.shown(value)
        return any(abs(shown - r) <= self.half_unit() for r in reported)

    def render(self, value: Decimal, unit: str, *, word_exponent: int | None = None) -> str:
        number = value.scaleb(-self.exponent).quantize(
            Decimal(1).scaleb(-self.places), rounding=ROUND_HALF_UP
        )
        digits = f"{abs(number):,.{self.places}f}"
        sign = "-" if number < 0 else ""
        if self.lang == "es":
            digits = digits.translate(str.maketrans(",.", ".,"))
        if unit == "USD/shares":
            return f"{sign}${digits}" if self.lang == "en" else f"{sign}{digits} d{_O}lares"
        words = _WORDS[self.lang][self.exponent if word_exponent is None else word_exponent]
        return f"{sign}${digits}{words}" if self.lang == "en" else f"{sign}{digits}{words}"


MONEY_STYLES = (Style(6, 0, "en"), Style(9, 1, "en"), Style(6, 0, "es"), Style(9, 1, "es"))
PER_SHARE_STYLES = (Style(0, 2, "en"), Style(0, 2, "es"))
PRINTED = {"USD": Style(6, 0, "en"), "USD/shares": Style(0, 2, "en")}  # as statements print


@dataclass(frozen=True)
class Base:
    ticker: str
    metric: str
    period: str
    value: Decimal
    unit: str
    reported: tuple[Decimal, ...]  # every value reported for the concept and period


@dataclass(frozen=True)
class Case:
    kind: str
    claim: Claim
    base: Base


async def load_bases(
    api: EdgarApi,
    tickers: tuple[str, ...] = TICKERS,
    metrics: tuple[str, ...] = METRICS,
    periods: tuple[str, ...] = PERIODS,
    *,
    filing_id: str | None = None,
) -> list[Base]:
    """Reported values; with `filing_id`, only those that filing reports, as it reported them."""
    bases = []
    for ticker in tickers:
        for metric in metrics:
            for period in periods:
                r = await get_xbrl_fact(api, ticker, metric, period, filing_id=filing_id)
                if not r.found or r.value is None or r.unit not in PRINTED:
                    continue
                reported = (r.value, *(a.value for a in r.alternatives))
                bases.append(Base(ticker, metric, period, r.value, r.unit, reported))
    return bases


def _other_period(period: str, periods: tuple[str, ...]) -> str | None:
    others = [p for p in periods if p != period]
    return others[0] if others else None


def xbrl_cases(bases: list[Base], periods: tuple[str, ...] = PERIODS) -> list[Case]:
    by_key = {(b.ticker, b.metric, b.period): b for b in bases}
    cases: list[Case] = []
    for b in bases:
        styles = PER_SHARE_STYLES if b.unit == "USD/shares" else MONEY_STYLES
        other_period = _other_period(b.period, periods)
        other_year = by_key.get((b.ticker, b.metric, other_period or ""))
        other_company = next(
            (
                o
                for o in bases
                if o.metric == b.metric and o.period == b.period and o.ticker != b.ticker
            ),
            None,
        )
        for style in styles:
            tick = Decimal(1).scaleb(style.exponent - style.places)
            shown = style.shown(b.value)
            altered: list[tuple[str, Decimal | None]] = [
                ("plus_1pct", b.value * Decimal("1.01")),
                ("minus_1pct", b.value * Decimal("0.99")),
                ("tick_up", shown + tick),
                ("tick_down", shown - tick),
                ("scale_up", b.value * 1000),
                ("scale_down", b.value / 1000),
                ("sign_flip", -b.value),
                ("wrong_year", other_year.value if other_year else None),
                ("other_company", other_company.value if other_company else None),
            ]

            def claim(text: str, lang: Lang, base: Base = b) -> Claim:
                return Claim(
                    text=text,
                    entity=base.ticker,
                    concept=base.metric,
                    period=base.period,
                    lang=lang,
                )

            cases.append(Case("true", claim(style.render(b.value, b.unit), style.lang), b))
            for kind, value in altered:
                if value is None or style.agrees(value, b.reported):
                    continue
                text = style.render(value, b.unit)
                cases.append(Case(kind, claim(text, style.lang), b))
            if style.lang == "es" and style.exponent == 9:
                text = style.render(b.value, b.unit, word_exponent=12)
                cases.append(Case("es_billon", claim(text, style.lang), b))
    return cases


async def text_cases(
    api: EdgarApi,
    documents: tuple[str, ...] = DOCUMENTS,
    metrics: tuple[str, ...] = METRICS,
    periods: tuple[str, ...] = TEXT_PERIODS,
) -> list[Case]:
    cases: list[Case] = []
    for ticker in documents:
        fid = (await search_filings(api, ticker, "10-K", limit=1)).filings[0].filing_id
        printed = await load_bases(api, (ticker,), metrics, periods, filing_id=fid)
        by_key = {(b.metric, b.period): b for b in printed}
        for b in printed:
            style = PRINTED[b.unit]
            cases.append(
                Case("text_true", Claim(text=style.render(b.value, b.unit), filing_id=fid), b)
            )
            plus = b.value * Decimal("1.01")
            if not style.agrees(plus, b.reported):
                text = style.render(plus, b.unit)
                cases.append(Case("text_plus_1pct", Claim(text=text, filing_id=fid), b))
            text = style.render(b.value * 1000, b.unit)
            cases.append(Case("text_scale_up", Claim(text=text, filing_id=fid), b))
            if b.unit == "USD":  # '$391,035' for $391,035 million
                text = Style(0, 0, "en").render(b.value.scaleb(-6), b.unit)
                cases.append(Case("text_scale_dropped", Claim(text=text, filing_id=fid), b))
            other = by_key.get((b.metric, _other_period(b.period, periods) or ""))
            if other is not None and not style.agrees(other.value, b.reported):
                claim = Claim(
                    text=style.render(other.value, b.unit),
                    entity=b.ticker,
                    concept=b.metric,
                    period=b.period,
                    filing_id=fid,
                )
                cases.append(Case("text_wrong_year_cited", claim, b))
    return cases


# ---------------------------------------------------------------------------------------------
# Running and reporting
# ---------------------------------------------------------------------------------------------


@dataclass
class Tally:
    cases: int = 0
    statuses: Counter[str] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    examples: list[tuple[Case, TieOutResult]] = field(default_factory=list)

    def add(self, case: Case, result: TieOutResult) -> None:
        self.cases += 1
        self.statuses[result.status] += 1
        self.reasons[result.reason] += 1
        if len(self.examples) < 2 or (
            result.reason != EXPECTED[case.kind] and len(self.examples) < 6
        ):
            self.examples.append((case, result))


async def run(checker: TieOutChecker, cases: list[Case]) -> dict[str, Tally]:
    tallies: dict[str, Tally] = {}
    for case in cases:
        result = await checker.check(case.claim)
        tallies.setdefault(case.kind, Tally()).add(case, result)
    return tallies


async def evaluate(api: EdgarApi) -> tuple[list[Base], dict[str, Tally]]:
    """Build both sets with the defaults above and check every case."""
    bases = await load_bases(api)
    cases = xbrl_cases(bases) + await text_cases(api)
    return bases, await run(TieOutChecker(api), cases)


def report(tallies: dict[str, Tally], bases: list[Base]) -> str:
    """Markdown summary: one row per kind, then the first examples of each."""
    altered = [t for kind, t in tallies.items() if kind not in {"true", "text_true"}]
    false_verified = sum(t.statuses["verified_xbrl"] for t in altered)
    total_altered = sum(t.cases for t in altered)
    lines = [
        "| Kind | Expected | Cases | verified_xbrl | found_in_text | unverifiable | Reasons |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for kind, expected in EXPECTED.items():
        t = tallies.get(kind)
        if t is None:
            continue
        reasons = ", ".join(f"{r} {n}" for r, n in t.reasons.most_common())
        lines.append(
            f"| {kind} | {expected} | {t.cases} | {t.statuses['verified_xbrl']} | "
            f"{t.statuses['found_in_text']} | {t.statuses['unverifiable']} | {reasons} |"
        )
    companies = len({b.ticker for b in bases})
    summary = [
        f"Bases: {len(bases)} reported values ({companies} companies). "
        f"Altered figures: {total_altered}; verified_xbrl among them: {false_verified}.",
        "",
        *lines,
        "",
        "## Examples",
        "",
    ]
    for kind in EXPECTED:
        t = tallies.get(kind)
        for case, result in t.examples if t else []:
            claim = case.claim
            where = " ".join(
                str(v) for v in (claim.entity, claim.concept, claim.period, claim.filing_id) if v
            )
            summary.append(
                f"- `{kind}` {claim.text!r} ({where}): **{result.status} / {result.reason}**. "
                f"{result.message}"
            )
    return "\n".join(summary) + "\n"
