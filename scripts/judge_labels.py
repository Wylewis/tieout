"""Validate the FinanceBench judge against labels written by a person (decision 040).

    uv run python scripts/judge_labels.py sheet <run_id>...      # 40 judged answers to label
    uv run python scripts/judge_labels.py agreement <run_id>...  # once `label` is filled

The sheet is <cache>/evals/judge-labels.csv. Write y (the answer is right against the
reference) or n in its `label` column. It quotes FinanceBench, so it is never committed.
"""

from __future__ import annotations

import argparse

from tieout.config import get_settings
from tieout.evals.harness import load_items, read_results, runs_dir
from tieout.evals.labels import agreement, write_sheet


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("sheet", "agreement"))
    parser.add_argument("run_ids", nargs="+")
    args = parser.parse_args()
    cache = get_settings().cache_dir
    runs = {r: read_results(runs_dir(cache) / r) for r in args.run_ids}
    path = cache / "evals" / "judge-labels.csv"
    if args.action == "sheet":
        items = {i.id: i for i in load_items("financebench", "test", cache)}
        print(f"wrote {write_sheet(runs, items, path)} answers to {path}")
        return
    a = agreement(runs, path)
    kappa = "n/a" if a.kappa is None else f"{a.kappa:.2f}"
    print(f"agreement {a.agree} of {a.labeled} ({a.rate:.1%}), Cohen's kappa {kappa}")
    print(f"judged right, labeled wrong: {', '.join(a.judge_too_lenient) or 'none'}")
    print(f"judged wrong, labeled right: {', '.join(a.judge_too_strict) or 'none'}")


if __name__ == "__main__":
    main()
