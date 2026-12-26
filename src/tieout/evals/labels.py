"""Validating the FinanceBench judge against labels written by a person (decision 040).

`sheet` draws judged answers at random and writes them to a CSV with an empty `label` column,
without the judge's verdict, so the person is not led by it. `agreement` compares the filled
sheet with the verdicts. The sheet quotes FinanceBench (CC BY-NC): it stays in the cache and is
never committed; an agreement report carries counts and question ids only.
"""

from __future__ import annotations

import csv
import random
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel

from tieout.errors import ConfigError
from tieout.evals.harness import EvalItem, ItemResult

FIELDS = ("run", "id", "question", "reference", "candidate", "label")
LABELS = {"y": True, "yes": True, "1": True, "n": False, "no": False, "0": False}
SHEET_SEED = 20261224

Results = Mapping[str, Mapping[str, ItemResult]]  # run id -> item id -> result


class Agreement(BaseModel):
    labeled: int
    agree: int
    kappa: float | None  # None: one of the two gave a single verdict throughout
    judge_too_lenient: list[str]  # judged right, labeled wrong
    judge_too_strict: list[str]

    @property
    def rate(self) -> float:
        return self.agree / self.labeled


def judged(runs: Results) -> list[tuple[str, str]]:
    return [
        (run, item)
        for run in sorted(runs)
        for item in sorted(runs[run])
        if runs[run][item].grade.graded_by == "judge"
    ]


def write_sheet(runs: Results, items: Mapping[str, EvalItem], path: Path, *, size: int = 40) -> int:
    """A seeded sample of judged answers, one per question while questions last."""
    pool = judged(runs)
    random.Random(SHEET_SEED).shuffle(pool)  # noqa: S311 - sampling, not security
    first: dict[str, tuple[str, str]] = {}
    for run, item in pool:
        first.setdefault(item, (run, item))
    rest = [p for p in pool if first[p[1]] != p]
    chosen = [*first.values(), *rest][:size]
    if path.exists():
        msg = f"{path} exists: it may hold labels, so it is not overwritten"
        raise ConfigError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # the BOM: Excel reads UTF-8
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        for run, item in chosen:
            source = items[item].financebench
            if source is None:
                msg = f"{item} is not a FinanceBench question"
                raise ConfigError(msg)
            text = runs[run][item].answer.text
            writer.writerow([run, item, source.question, source.answer, text, ""])
    return len(chosen)


def _kappa(pairs: Sequence[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa: agreement beyond what the two rates of "right" would give by chance."""
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    p, q = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    chance = p * q + (1 - p) * (1 - q)
    return None if chance == 1 else (observed - chance) / (1 - chance)


def agreement(runs: Results, path: Path) -> Agreement:
    pairs: list[tuple[bool, bool]] = []
    lenient, strict = [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            mark = row["label"].strip().lower()
            if not mark:
                continue
            if mark not in LABELS:
                msg = f"{row['id']}: label {row['label']!r} is not y or n"
                raise ConfigError(msg)
            person, judge = LABELS[mark], runs[row["run"]][row["id"]].grade.correct
            pairs.append((judge, person))
            if judge and not person:
                lenient.append(row["id"])
            if person and not judge:
                strict.append(row["id"])
    if not pairs:
        msg = f"{path} has no labels yet: write y or n in its label column"
        raise ConfigError(msg)
    return Agreement(
        labeled=len(pairs),
        agree=sum(a == b for a, b in pairs),
        kappa=_kappa(pairs),
        judge_too_lenient=lenient,
        judge_too_strict=strict,
    )
