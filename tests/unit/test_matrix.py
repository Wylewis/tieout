"""The ablation matrix and its Pareto plot, on synthetic runs whose answers are known."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.test_report import config, result
from tieout.errors import ConfigError
from tieout.evals.harness import ItemResult, RunConfig
from tieout.evals.matrix import (
    Matrix,
    build_matrix,
    config_name,
    excluding,
    matrix_markdown,
    model_name,
    of_kinds,
    shared,
)

HAIKU, SONNET, QWEN = (
    "anthropic:claude-haiku-5-5",
    "anthropic:claude-sonnet-5-5",
    "ollama:qwen3.5:9b",
)
IDS = [f"q{n}-en" for n in range(10)]
Run = tuple[RunConfig, dict[str, ItemResult]]


def run(model: str, right: int, usd: str, *, verify: bool = True, calc: bool = True) -> Run:
    """`right` of the ten items answered right, each costing `usd`."""
    rows = [
        result(
            i,
            "right" if n < right else "wrong",
            cluster=f"C{n % 5}",
            usd=usd,
            fabricated=0 if n < right else 1,
            readable=1,
            figures=1,
            backed=1,
        )
        for n, i in enumerate(IDS)
    ]
    run_id = f"{model_name(model)}-{config_name(verify, calc)}"
    cfg = config(IDS, run_id).model_copy(update={"model": model, "verify": verify, "calc": calc})
    return cfg, {r.id: r for r in rows}


RUNS = [
    run(HAIKU, 9, "0.001"),
    run(HAIKU, 6, "0.0009", verify=False),
    run(HAIKU, 8, "0.0008", calc=False),
    run(SONNET, 10, "0.013"),
    run(SONNET, 9, "0.012", verify=False),
    run(QWEN, 5, "0"),
]


@pytest.fixture(scope="module")
def matrix() -> Matrix:
    return build_matrix(RUNS)


def test_each_full_run_is_paired_with_its_ablations(matrix: Matrix) -> None:
    effects = {(a.model, a.part): a.effect for a in matrix.ablations}
    assert set(effects) == {(HAIKU, "verifier"), (HAIKU, "calculator"), (SONNET, "verifier")}
    verifier = effects[(HAIKU, "verifier")]
    assert verifier.items == 10
    assert verifier.accuracy is not None
    assert verifier.accuracy.value == pytest.approx(0.3)  # 9 right with it, 6 without
    assert verifier.answers_fabricating is not None
    assert verifier.answers_fabricating.value == pytest.approx(-0.3)


def test_the_frontier_holds_the_runs_no_other_beats_on_cost_and_accuracy(matrix: Matrix) -> None:
    on = {r.label for r in matrix.rows if r.pareto}
    # qwen: cheapest; Haiku no calculator: cheaper than full Haiku, better than qwen; Haiku
    # full: better than both; Sonnet full: the most accurate. Haiku without the verifier costs
    # more than Haiku without the calculator and is less accurate.
    assert on == {
        "qwen3.5:9b (local), full",
        "Haiku 5.5, no calculator",
        "Haiku 5.5, full",
        "Sonnet 5.5, full",
    }


def test_the_markdown_has_every_configuration_and_each_ablation(matrix: Matrix) -> None:
    text = matrix_markdown(matrix)
    assert text.count("| Haiku 5.5, ") == 3
    assert "| Haiku 5.5: verifier | 10 | +30.0 pp" in text
    assert "| qwen3.5:9b (local), full |" in text
    assert "$0.0000" in text


def test_runs_over_other_items_are_refused() -> None:
    cfg, results = RUNS[1]
    other = (cfg.model_copy(update={"data": "another-version"}), results)
    with pytest.raises(ConfigError, match="same items"):
        build_matrix([RUNS[0], other])


def test_the_pareto_plot_is_written_light_and_dark(matrix: Matrix, tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    from tieout.evals.pareto import plot_pareto  # noqa: PLC0415 - plots extra

    written = plot_pareto(matrix, tmp_path / "pareto")
    assert sorted(p.name for p in written) == [
        "pareto-dark.png",
        "pareto-dark.svg",
        "pareto-light.png",
        "pareto-light.svg",
    ]
    svg = (tmp_path / "pareto-light.svg").read_text(encoding="utf-8")
    assert "Haiku 5.5" in svg
    assert "Pareto frontier" in svg


def test_model_names() -> None:
    assert model_name(HAIKU) == "Haiku 5.5"
    assert model_name(QWEN) == "qwen3.5:9b (local)"
    assert model_name("replay:runs") == "replay:runs"


def test_a_company_is_left_out_of_every_run() -> None:
    # q1 is a cross-company question that also asks about C0; q0 and q5 are C0's own
    kept = excluding(RUNS, ["c0"], {"q1-en": ["C1", "C0"]})
    for cfg, results in kept:
        assert cfg.item_ids == [i for i in IDS if i not in {"q0-en", "q1-en", "q5-en"}]
        assert set(results) == set(cfg.item_ids)
    m = build_matrix(kept, ["c0"])
    assert m.items == 7
    assert m.companies_excluded == ["C0"]
    assert "## tieout-xbrl dev, without C0: 6 configurations, 7 items each" in matrix_markdown(m)


def test_only_some_kinds_of_question() -> None:
    growth = {i for n, i in enumerate(IDS) if n % 2}
    runs = [
        (
            cfg,
            {
                i: r.model_copy(update={"kind": "growth" if i in growth else "lookup"})
                for i, r in results.items()
            },
        )
        for cfg, results in RUNS
    ]
    kept = of_kinds(runs, ["growth"])
    assert all(set(cfg.item_ids) == growth == set(results) for cfg, results in kept)
    m = build_matrix(kept, kinds=["growth"])
    assert "## tieout-xbrl dev, growth only: 6 configurations, 5 items each" in matrix_markdown(m)


def _regraded(update: dict[str, object], ids: set[str]) -> list[Run]:
    return [
        (
            cfg,
            {
                i: r.model_copy(update={"grade": r.grade.model_copy(update=update)})
                if i in ids
                else r
                for i, r in results.items()
            },
        )
        for cfg, results in RUNS
    ]


def test_accuracy_from_a_judge_nobody_validated_is_withheld() -> None:
    judged = _regraded({"graded_by": "judge"}, {"q3-en"})
    m = build_matrix(judged)
    assert m.accuracy_withheld
    assert all(r.summary.accuracy is None and not r.pareto for r in m.rows)
    assert all(a.effect.accuracy is None for a in m.ablations)
    assert "Accuracy is withheld" in matrix_markdown(m)
    shown = build_matrix(judged, judge_validated=True)
    assert not shown.accuracy_withheld
    assert all(r.summary.accuracy is not None for r in shown.rows)


def test_untraced_answers_are_those_that_show_a_number_without_a_source() -> None:
    cfg, results = RUNS[0]
    rows = dict(results)
    rows["q0-en"] = rows["q0-en"].model_copy(update={"statuses": ["verified_xbrl", "unverifiable"]})
    rows["q1-en"] = rows["q1-en"].model_copy(update={"statuses": ["found_in_text"]})
    typed = rows["q2-en"].grade.model_copy(update={"undeclared": 1})
    rows["q2-en"] = rows["q2-en"].model_copy(update={"grade": typed})
    held = result("q3-en", "false_abstention", cluster="C3", undeclared=2)
    rows["q3-en"] = held  # declined: the reader sees no number
    unbacked = build_matrix([(cfg, rows)]).rows[0].summary.answers_unbacked
    assert unbacked is not None
    assert (unbacked.value, unbacked.n) == (0.2, 10)


def test_a_run_over_a_sample_only_compares_over_the_items_it_has() -> None:
    cfg, results = RUNS[0]
    sample = IDS[2:6]
    part: Run = (
        cfg.model_copy(update={"run_id": "sample", "model": QWEN, "item_ids": sample}),
        {i: results[i] for i in sample},
    )
    with pytest.raises(ConfigError, match="--shared"):
        build_matrix([RUNS[0], part])
    m = build_matrix(shared([RUNS[0], part]))
    assert m.items == 4
    assert [r.summary.planned for r in m.rows] == [4, 4]
