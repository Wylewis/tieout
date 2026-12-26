"""The judge's validation sheet and its agreement with a person's labels."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from tests.unit.test_report import result
from tieout.errors import ConfigError
from tieout.evals.financebench import FinanceBenchItem
from tieout.evals.harness import EvalItem, ItemResult
from tieout.evals.labels import FIELDS, agreement, write_sheet


def item(item_id: str) -> EvalItem:
    source = FinanceBenchItem(
        financebench_id=item_id,
        company="ACME",
        doc_name="ACME_2022_10K",
        doc_type="10k",
        doc_period=2022,
        question_type="domain-relevant",
        question_reasoning=None,
        question=f"question {item_id}",
        answer="reference",
        justification=None,
        evidence=[],
    )
    return EvalItem(
        id=item_id,
        dataset="financebench",
        lang="en",
        kind="domain-relevant",
        cluster="ACME",
        question=source.question,
        answerable=True,
        financebench=source,
    )


ITEMS = {f"f{n}": item(f"f{n}") for n in range(6)}


def graded(right: set[int], by: str = "judge") -> dict[str, ItemResult]:
    rows = [result(f"f{n}", "right" if n in right else "wrong", graded_by=by) for n in range(6)]
    return {r.id: r for r in rows}


RUNS = {"a": graded({0, 1, 2}), "b": graded({0, 1, 2, 3}), "code": graded({0}, by="exact")}


def fill(path: Path, labels: dict[str, str]) -> None:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows({**r, "label": labels.get(r["id"], "")} for r in rows)


def test_the_sheet_covers_each_question_before_repeating_one(tmp_path: Path) -> None:
    path = tmp_path / "sheet.csv"
    assert write_sheet(RUNS, ITEMS, path, size=6) == 6
    text = path.read_text(encoding="utf-8-sig")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert {r["id"] for r in rows} == set(ITEMS)
    assert {r["run"] for r in rows} <= {"a", "b"}  # answers graded by code need no judge
    assert all(r["label"] == "" for r in rows)
    assert "verdict" not in text.splitlines()[0]
    with pytest.raises(ConfigError, match="not overwritten"):
        write_sheet(RUNS, ITEMS, path)


def test_agreement_counts_and_names_the_disagreements(tmp_path: Path) -> None:
    path = tmp_path / "sheet.csv"
    runs = {"a": RUNS["a"]}  # the judge: f0, f1, f2 right; f3, f4, f5 wrong
    write_sheet(runs, ITEMS, path)
    with pytest.raises(ConfigError, match="no labels yet"):
        agreement(runs, path)
    fill(path, {"f0": "y", "f1": "Y", "f2": "n", "f3": "yes", "f4": "n", "f5": "0"})
    a = agreement(runs, path)
    assert (a.labeled, a.agree) == (6, 4)
    assert a.kappa == pytest.approx(1 / 3)  # 4/6 observed, 1/2 by chance
    assert a.judge_too_lenient == ["f2"]
    assert a.judge_too_strict == ["f3"]
    fill(path, {"f0": "maybe"})
    with pytest.raises(ConfigError, match="not y or n"):
        agreement(runs, path)


def test_kappa_is_undefined_when_everyone_gives_one_verdict(tmp_path: Path) -> None:
    path = tmp_path / "sheet.csv"
    write_sheet({"a": RUNS["a"]}, ITEMS, path)
    fill(path, {"f0": "y", "f1": "y"})
    a = agreement({"a": RUNS["a"]}, path)
    assert (a.rate, a.kappa) == (1.0, None)
