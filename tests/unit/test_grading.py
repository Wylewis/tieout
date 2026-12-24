"""Grading: the value an answer gives, decreases, units, abstentions, the oracle, FinanceBench."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from tests.helpers import company_facts, fact
from tieout.agent.schema import Answer, DraftAnswer, DraftFigure
from tieout.evals.grading import (
    Oracle,
    Printed,
    Verdict,
    cited_documents,
    derived_values,
    grade_abstention,
    grade_financebench,
    grade_xbrl,
    numeric_reference,
)
from tieout.evals.xbrl_set import CENT_TOL, MILLION_TOL, PCT_TOL, Gold, GoldInput, XbrlItem
from tieout.sec.models import parse_company_facts
from tieout.verify.quantity import Lang, parse_quantity
from tieout.verify.tieout import Derivation, DerivationInput

REV23, REV24 = Decimal(200_000_000), Decimal(193_600_000)  # a 3.2% decrease


def gold_input(fy: int, value: Decimal, metric: str = "revenue") -> GoldInput:
    return GoldInput(
        ticker="EXM",
        metric=metric,
        tag="us-gaap:Revenues",
        fy=fy,
        start=date(fy - 1, 10, 1),
        end=date(fy, 9, 30),
        value=value,
        accn=f"accn-{fy}",
    )


GROWTH = Gold(
    value=Decimal("-3.2"),
    unit="percent",
    tolerance=PCT_TOL,
    expression="pct_change(a, b)",
    inputs=[gold_input(2023, REV23), gold_input(2024, REV24)],
)
LOOKUP = Gold(
    value=Decimal(101_832_000_000),
    unit="USD",
    tolerance=MILLION_TOL,
    expression="a",
    inputs=[gold_input(2024, Decimal(101_832_000_000))],
)
EPS = Gold(
    value=Decimal("6.11"),
    unit="USD/shares",
    tolerance=CENT_TOL,
    expression="a",
    inputs=[gold_input(2024, Decimal("6.11"), "eps_diluted")],
)


def item(gold: Gold | None, kind: str = "growth") -> XbrlItem:
    return XbrlItem(
        id=f"xbrl-exm-{kind}-en",
        question_id=f"xbrl-exm-{kind}",
        split="dev",
        lang="en",
        kind=kind,  # type: ignore[arg-type]
        tickers=["EXM"],
        question="?",
        answerable=gold is not None,
        gold=gold,
    )


def answer(prose: str, *figures: tuple[str, bool], lang: Lang = "en", **extra: Any) -> Answer:
    """Figures as (text, key), placeholders f1, f2, ... in order."""
    draft = DraftAnswer(
        answer=prose,
        figures=[
            DraftFigure(id=f"f{n}", text=text, key=key) for n, (text, key) in enumerate(figures, 1)
        ],
        abstain=extra.pop("abstain", False),
    )
    return Answer(
        question="?",
        lang=lang,
        model="test",
        text=prose,
        abstained=extra.pop("abstained", draft.abstain),
        draft=draft,
        **extra,
    )


@pytest.fixture(scope="module")
def oracle() -> Oracle:
    facts = company_facts(
        1,
        "Example",
        {
            "us-gaap:Revenues": {
                "USD": [
                    fact("2023-09-30", int(REV23), start="2022-10-01"),
                    fact("2024-09-30", int(REV24), start="2023-10-01"),
                ]
            },
            "us-gaap:EffectiveIncomeTaxRateContinuingOperations": {
                "pure": [fact("2024-09-30", "0.162", start="2023-10-01")]
            },
        },
    )
    return Oracle({"EXM": parse_company_facts(facts)})


# --------------------------------------------------------------------------------------------
# Right and wrong
# --------------------------------------------------------------------------------------------


def test_a_decrease_written_as_a_positive_figure_next_to_fell_is_right(oracle: Oracle) -> None:
    g = grade_xbrl(item(GROWTH), answer("Revenue fell {f1}.", ("3.2%", True)), oracle)
    assert (g.outcome, g.correct, g.value) == ("right", True, Decimal("-3.2"))
    assert g.graded_by == "exact"


def test_the_same_figure_without_a_word_for_a_decrease_is_wrong(oracle: Oracle) -> None:
    g = grade_xbrl(item(GROWTH), answer("Revenue changed by {f1}.", ("3.2%", True)), oracle)
    assert (g.outcome, g.correct) == ("wrong", False)


def test_a_spanish_decrease_counts_too(oracle: Oracle) -> None:
    a = answer("Los ingresos cayeron un {f1}.", ("3.2%", True), lang="es")
    assert grade_xbrl(item(GROWTH), a, oracle).correct


def test_the_key_figure_is_the_answer(oracle: Oracle) -> None:
    a = answer(
        "Revenue went from {f1} to {f2}, down {f3}.",
        ("$200 million", False),
        ("$193.6 million", False),
        ("3.3%", True),
    )
    g = grade_xbrl(item(GROWTH), a, oracle)
    assert (g.outcome, g.value, g.close) == ("wrong", Decimal("-3.3"), False)  # 0.1 off, > 1%
    assert (g.figures, g.readable, g.fabricated) == (3, 3, 0)


def test_millions_must_match_to_the_million_and_close_is_within_one_percent(
    oracle: Oracle,
) -> None:
    exact = grade_xbrl(item(LOOKUP, "lookup"), answer("{f1}", ("$101,832 million", True)), oracle)
    rounded = grade_xbrl(item(LOOKUP, "lookup"), answer("{f1}", ("$101.8 billion", True)), oracle)
    assert (exact.correct, exact.close) == (True, True)
    assert (rounded.correct, rounded.close) == (False, True)


def test_dollars_answer_a_per_share_question_and_a_percent_does_not_answer_dollars(
    oracle: Oracle,
) -> None:
    assert grade_xbrl(item(EPS, "lookup"), answer("{f1}", ("$6.11", True)), oracle).correct
    g = grade_xbrl(item(LOOKUP, "lookup"), answer("{f1}", ("12.5%", True)), oracle)
    assert (g.outcome, g.value) == ("wrong", None)


def test_a_number_in_the_prose_is_used_when_nothing_is_declared(oracle: Oracle) -> None:
    g = grade_xbrl(item(LOOKUP, "lookup"), answer("It was $101,832 million."), oracle)
    assert g.correct
    assert (g.figures, g.undeclared) == (0, 1)


# --------------------------------------------------------------------------------------------
# Abstentions and errors
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answerable", "abstained", "error", "outcome", "correct"),
    [
        (False, True, None, "abstained", True),
        (False, False, None, "answered_unanswerable", False),
        (True, True, None, "false_abstention", False),
        (True, False, "UsageLimitExceeded: cost", "error", False),
        (False, False, "ModelHTTPError: 529", "error", False),
    ],
)
def test_abstention_outcomes(
    answerable: bool, abstained: bool, error: str | None, outcome: str, correct: bool
) -> None:
    a = answer("I can't.", abstained=abstained, error=error)
    g = grade_abstention(answerable, a)
    assert g is not None
    assert (g.outcome, g.correct) == (outcome, correct)


def test_two_answers_are_graded_on_their_value() -> None:
    assert grade_abstention(True, answer("{f1}", ("1%", True))) is None


def test_an_answer_to_an_unanswerable_question_is_checked_for_fabrication(oracle: Oracle) -> None:
    g = grade_xbrl(
        item(None, "missing"), answer("Gross profit was {f1}.", ("$77.7 million", True)), oracle
    )
    assert (g.outcome, g.fabricated, g.readable) == ("answered_unanswerable", 1, 1)


def test_a_draft_the_verifier_held_back_shows_no_figure(oracle: Oracle) -> None:
    held_back = answer("Revenue was {f1}.", ("$999 million", True), abstained=True)
    g = grade_xbrl(item(GROWTH), held_back, oracle)
    assert (g.outcome, g.figures, g.readable, g.fabricated) == ("false_abstention", 0, 0, 0)
    shown = grade_xbrl(item(GROWTH), answer("Revenue was {f1}.", ("$999 million", True)), oracle)
    assert (shown.readable, shown.fabricated) == (1, 1)


def test_an_english_number_typed_into_a_spanish_answer_is_read_both_ways(oracle: Oracle) -> None:
    real, invented = "$193,600 thousand", "$123,456 thousand"  # REV24, and no one's revenue
    g = grade_xbrl(item(GROWTH), answer(f"Fueron {real}.", lang="es"), oracle)
    assert (g.undeclared, g.fabricated) == (1, 0)
    g = grade_xbrl(item(GROWTH), answer(f"Fueron {invented}.", lang="es"), oracle)
    assert (g.undeclared, g.fabricated) == (1, 1)


def test_an_answerable_item_without_gold_is_a_bug(oracle: Oracle) -> None:
    broken = item(GROWTH).model_copy(update={"gold": None})
    with pytest.raises(ValueError, match="no gold"):
        grade_xbrl(broken, answer("{f1}", ("1%", True)), oracle)


# --------------------------------------------------------------------------------------------
# The fabricated-figure oracle and citations
# --------------------------------------------------------------------------------------------


def test_reported_values_inputs_and_their_differences_ground_figures(oracle: Oracle) -> None:
    a = answer(
        "Revenue was {f1}, {f2} less than the {f3} before, a tax rate of {f4}; also {f5}.",
        ("$193.6 million", False),
        ("$6.4 million", False),  # REV23 - REV24
        ("$200 million", False),
        ("16.2%", False),  # a reported ratio, as a percentage
        ("$55.5 million", True),  # nothing reported or derived
    )
    g = grade_xbrl(item(GROWTH), a, oracle)
    assert (g.readable, g.fabricated) == (5, 1)


def test_a_rate_computed_from_other_reported_amounts_is_wrong_but_not_fabricated(
    oracle: Oracle,
) -> None:
    """The answer uses other reported values than the gold's: its growth is real arithmetic."""
    other = Gold(**(GROWTH.model_dump() | {"value": Decimal("2.5"), "inputs": []}))
    a = answer(
        "Revenue fell {f3}, from {f1} to {f2}.",
        ("$200 million", False),
        ("$193.6 million", False),
        ("3.2%", True),
    )
    g = grade_xbrl(item(other), a, oracle)
    assert (g.outcome, g.fabricated) == ("wrong", 0)
    alone = answer("Revenue fell {f1}.", ("3.2%", True))  # nothing stated to derive it from
    assert grade_xbrl(item(other), alone, oracle).fabricated == 1


def test_derived_values_include_the_change_and_the_ratio_of_the_inputs() -> None:
    derived = derived_values(GROWTH)
    assert Decimal(-6_400_000) in derived["USD"]
    assert Decimal("-3.2") in derived["percent"]
    assert Decimal("0.968") in derived["number"]


FILING = (
    b"<table><tr><td>Cash and cash equivalents</td><td>$</td><td>6,293</td><td>(8,805)</td>"
    b"</tr></table><p>A gross margin of 54.6&#160;percent in FY2025.</p>"
)


@pytest.mark.parametrize(
    ("text", "held"),
    [
        ("$6,293 million", True),
        ("$6.3 billion", True),  # less precise than printed: fine
        ("$6,293.4 million", False),  # more precise than anything printed
        ("-$8,805 million", True),  # printed in parentheses
        ("54.6%", True),
        ("$6,294 million", False),
        ("2025", False),  # part of "FY2025", not a number printed alone
    ],
)
def test_printed_numbers_ground_a_figure_at_its_precision(text: str, held: bool) -> None:
    assert Printed.from_html(FILING).holds(parse_quantity(text, "en")) is held


def test_a_figure_printed_in_a_cited_filing_is_not_fabricated(oracle: Oracle) -> None:
    """Chevron's cash and cash equivalents ($6,293 million) is printed in its 10-K but is no
    XBRL value: the baseline's oracle counted it fabricated."""
    printed = [Printed.from_html(FILING)]
    a = answer("Cash was {f1}.", ("$6,293 million", True))
    assert grade_xbrl(item(GROWTH), a, oracle).fabricated == 1
    assert grade_xbrl(item(GROWTH), a, oracle, printed=printed).fabricated == 0


def test_cited_documents_are_the_filings_of_used_figures_and_their_inputs() -> None:
    draft = DraftAnswer(
        answer="{f1} {f2}",
        figures=[
            DraftFigure(id="f1", text="$1", filing_id="1:0000000001-25-000001", item="8"),
            DraftFigure(
                id="f2",
                text="2%",
                derivation=Derivation(
                    expression="a",
                    inputs=[
                        DerivationInput(
                            name="a", text="$1", filing_id="1:0000000001-25-000002", item="Ex 99.1"
                        ),
                        DerivationInput(name="b", text="$1", filing_id="1:0000000001-25-000001"),
                    ],
                ),
            ),
            DraftFigure(id="f3", text="$3", filing_id="1:0000000001-25-000003"),  # unused
        ],
    )
    a = Answer(question="?", lang="en", model="t", text="", abstained=False, draft=draft)
    assert cited_documents(a) == [
        ("1:0000000001-25-000001", None),
        ("1:0000000001-25-000002", "EX-99.1"),
    ]


def test_backed_counts_the_figures_their_citations_tie_out(oracle: Oracle) -> None:
    a = answer("{f1} and {f2}", ("3.2%", True), ("$1 million", False))
    g = grade_xbrl(item(GROWTH), a, oracle, statuses=["verified_xbrl", "unverifiable"])
    assert (g.backed, g.figures) == (1, 2)
    assert grade_xbrl(item(GROWTH), a, oracle).backed is None


# --------------------------------------------------------------------------------------------
# FinanceBench
# --------------------------------------------------------------------------------------------


def test_a_reference_that_is_one_number_is_read_with_the_unit_the_question_asks() -> None:
    usd = numeric_reference("What is the FY2018 capex (in USD millions) for 3M?", "$1577.00")
    assert usd is not None
    assert (usd.unit, usd.scale, usd.value) == ("USD", Decimal(10) ** 6, Decimal("1577.00"))
    assert usd.tolerance == Decimal("15.77")  # 1% beats half a cent
    pct = numeric_reference("What is the FY2022 operating margin?", "12.5%")
    assert pct is not None
    assert (pct.unit, pct.tolerance) == ("percent", Decimal("0.125"))
    ratio = numeric_reference("What is the quick ratio?", "0.96")
    assert ratio is not None
    assert (ratio.unit, ratio.tolerance) == ("number", Decimal("0.0096"))  # 1% of 0.96
    assert numeric_reference("Is it healthy?", "Yes. The quick ratio is 0.96.") is None


def test_a_numeric_financebench_answer_is_graded_by_code() -> None:
    q = "What is the FY2018 capital expenditure amount (in USD millions) for 3M?"
    right = grade_financebench(q, "$1577.00", answer("{f1}", ("$1,577 million", True)))
    wrong = grade_financebench(q, "$1577.00", answer("{f1}", ("$1,477 million", True)))
    assert (right.outcome, right.graded_by, right.value) == ("right", "exact", Decimal(1577))
    assert wrong.outcome == "wrong"


def test_other_financebench_answers_need_the_judge() -> None:
    q, ref = "Is 3M's liquidity healthy?", "No. The quick ratio is 0.96."
    a = answer("Its quick ratio of {f1} is below one.", ("0.96", True))
    with pytest.raises(ValueError, match="judge"):
        grade_financebench(q, ref, a)
    g = grade_financebench(q, ref, a, verdict=Verdict(correct=True, reason="Same ratio."))
    assert (g.outcome, g.graded_by, g.note) == ("right", "judge", "Same ratio.")
    declined = grade_financebench(q, ref, answer("I can't.", abstained=True))
    assert declined.outcome == "false_abstention"
