"""Run metrics on synthetic results whose answers are known."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from tieout.agent.schema import Answer, RunCost
from tieout.evals.grading import Grade
from tieout.evals.harness import ItemResult, RunConfig
from tieout.evals.report import Metric, compare, comparison_markdown, markdown, summarize


def result(
    item_id: str,
    outcome: str,
    *,
    cluster: str = "AAA",
    lang: str = "en",
    kind: str = "lookup",
    usd: str = "0.002",
    seconds: float = 10.0,
    **grade: Any,
) -> ItemResult:
    correct = outcome in {"right", "abstained"}
    answerable = outcome not in {"abstained", "answered_unanswerable"}
    return ItemResult(
        id=item_id,
        dataset="tieout-xbrl",
        lang=lang,  # type: ignore[arg-type]
        kind=kind,
        cluster=cluster,
        answerable=answerable,
        grade=Grade(outcome=outcome, correct=correct, close=correct, **grade),  # type: ignore[arg-type]
        answer=Answer(
            question="?",
            lang=lang,  # type: ignore[arg-type]
            model="test",
            text="",
            abstained=outcome in {"abstained", "false_abstention"},
            cost=RunCost(
                requests=3, tool_calls=2, input_tokens=1000, output_tokens=200, usd=Decimal(usd)
            ),
            seconds=seconds,
        ),
    )


ROWS = [
    result("q1-en", "right", fabricated=0, readable=2, figures=2, backed=2),
    result("q1-es", "wrong", lang="es", fabricated=1, readable=2, figures=2, backed=1),
    result(
        "q2-en",
        "right",
        cluster="BBB",
        kind="growth",
        fabricated=0,
        readable=1,
        figures=1,
        backed=1,
    ),
    result("q3-en", "abstained", cluster="BBB", kind="missing", fabricated=0),
    result(
        "q4-en",
        "answered_unanswerable",
        cluster="CCC",
        kind="missing",
        fabricated=1,
        readable=1,
        figures=1,
        backed=0,
    ),
    result("q5-en", "false_abstention", cluster="CCC", fabricated=0),
    result("q6-en", "error", cluster="CCC", usd="0.010", seconds=40.0),
]


def value(m: Metric | None) -> float:
    assert m is not None
    return m.value


def config(ids: list[str], run_id: str = "run-a") -> RunConfig:
    return RunConfig(
        run_id=run_id,
        dataset="tieout-xbrl",
        split="dev",
        model="anthropic:claude-haiku-5-5",
        verify=False,
        calc=True,
        judge_model="",
        retrieval_mode="rerank",
        item_ids=ids,
        data="hash",
        max_usd=Decimal(1),
        max_usd_per_question=Decimal("0.10"),
        concurrency=2,
    )


def test_the_metrics_count_what_they_say() -> None:
    results = {r.id: r for r in ROWS}
    s = summarize(config([*results, "never-run"]), results)
    assert (s.planned, s.graded) == (8, 7)
    assert s.outcomes["right"] == 2
    assert value(s.accuracy) == pytest.approx(3 / 7)  # 2 right + 1 abstained
    assert value(s.answerable_accuracy) == pytest.approx(2 / 5)
    assert value(s.correct_abstention) == pytest.approx(1 / 2)
    assert value(s.false_abstention) == pytest.approx(1 / 5)
    assert value(s.fabricated_figures) == pytest.approx(2 / 6)  # over readable figures
    assert value(s.answers_fabricating) == pytest.approx(2 / 4)  # over answers given
    assert value(s.citation_precision) == pytest.approx(4 / 6)
    assert value(s.errors) == pytest.approx(1 / 7)
    assert set(s.by_lang) == {"en", "es"}
    assert s.by_kind["missing"].value == pytest.approx(1 / 2)
    assert s.usage is not None
    assert s.usage.usd_total == Decimal("0.022")
    assert (s.usage.seconds_p50, s.usage.seconds_p90) == (10.0, 40.0)


def test_the_markdown_report_has_every_metric() -> None:
    results = {r.id: r for r in ROWS}
    text = markdown(summarize(config(list(results)), results))
    for row in ("| accuracy |", "| citation precision |", "| accuracy by kind |", "Cost: $0.0220"):
        assert row in text
    assert "?" not in text  # no question text in reports


def test_a_comparison_is_paired_on_shared_items() -> None:
    first = {r.id: r for r in ROWS}
    better = {
        r.id: r.model_copy(update={"grade": r.grade.model_copy(update={"correct": True})})
        for r in ROWS[:5]
    }
    c = compare(first, better, ("run-a", "run-b"))
    assert c.items == 5
    assert value(c.accuracy) == pytest.approx(2 / 5)
    assert "+40.0 pp" in comparison_markdown(c)


def test_metrics_with_nothing_to_count_are_left_out() -> None:
    only = {"q1-en": ROWS[0]}
    s = summarize(config(["q1-en"]), only)
    assert s.correct_abstention is None
    assert "| correct abstention | n/a |" in markdown(s)
