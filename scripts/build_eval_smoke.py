"""Build, or check, the CI eval smoke: a recorded TieOut-XBRL dev run, replayed offline.

Build copies the run's saved model conversations into tests/fixtures/eval-smoke/traces, one per
item. It then replays the run against the real SEC with an empty staging cache, so the cache
records exactly the SEC responses the replay needs (companyfacts untrimmed: the oracle reads all
of them), and writes those to tests/fixtures/eval-smoke/sec and the replayed grades to
expected.json. Needs SEC_USER_AGENT in .env; calls no model.

    uv run python scripts/build_eval_smoke.py --run smoke3-haiku-dev10-verify

Check compares a replayed run's grades with expected.json. CI replays the run with the CLI,
offline, then checks it:

    uv run python scripts/build_eval_smoke.py --check <run_dir>

SEC EDGAR data is public domain (U.S. government work), so committing it is fine.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from tieout.agent.backends import build_backend
from tieout.config import Settings, get_settings
from tieout.evals import harness as h
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.verify.tieout import TieOutChecker

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "eval-smoke"
TRACES = OUT / "traces"
SEC = OUT / "sec"
EXPECTED = OUT / "expected.json"
STAGING = ROOT / ".cache" / "eval-smoke-staging"
RUN_ID = "eval-smoke"


def grades(results: dict[str, h.ItemResult]) -> dict[str, dict[str, Any]]:
    """What the smoke compares: each item's outcome, fabricated and backed figures, statuses."""
    return {
        rid: {
            "outcome": r.grade.outcome,
            "fabricated": r.grade.fabricated,
            "backed": r.grade.backed,
            "statuses": r.statuses,
            "repaired": r.answer.repaired,
        }
        for rid, r in sorted(results.items())
    }


async def replay(settings: Settings, source: h.RunConfig, limit: int) -> dict[str, h.ItemResult]:
    items, config = h.plan_run(
        "tieout-xbrl",
        source.split,
        model=f"replay:{TRACES.relative_to(ROOT)}",
        verify=source.verify,
        calc=source.calc,
        settings=settings,
        limit=limit,
        run_id=RUN_ID,
        max_usd=Decimal(0),
    )
    run_dir, _ = h.open_run(config, h.runs_dir(settings.cache_dir))
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        reader = SectionReader(api)
        runner = h.EvalRunner(
            config,
            backend=build_backend(config.model, settings),
            services=h.Services(
                api, reader, FilingSearcher(reader, mode="bm25"), TieOutChecker(api, reader)
            ),
            oracle=await h.build_oracle(api, items),
            judge=None,
            run_dir=run_dir,
        )
        outcome = await runner.run(items)
    return outcome.results


def build(run_id: str) -> None:
    settings = get_settings()
    source_dir = h.runs_dir(settings.cache_dir) / run_id
    source, results = h.read_config(source_dir), h.read_results(source_dir)
    if source.dataset != "tieout-xbrl" or source.split != "dev":
        sys.exit(f"{run_id} is a {source.dataset} {source.split} run: the smoke replays dev")
    shutil.rmtree(TRACES, ignore_errors=True)
    TRACES.mkdir(parents=True)
    for rid, r in results.items():
        if r.answer.trace_path is None:
            sys.exit(f"{rid} has no saved conversation")
        messages = Path(r.answer.trace_path).with_suffix(".messages.json")
        shutil.copyfile(messages, TRACES / f"{rid}.messages.json")

    shutil.rmtree(STAGING, ignore_errors=True)
    staging = settings.model_copy(update={"cache_dir": STAGING, "retrieval_mode": "bm25"})
    replayed = asyncio.run(replay(staging, source, len(results)))
    if set(replayed) != set(results):
        sys.exit(f"the replay ran other items: {sorted(set(replayed) ^ set(results))}")

    shutil.rmtree(SEC, ignore_errors=True)
    for host in STAGING.iterdir():
        if host.is_dir() and host.name != "evals":
            shutil.copytree(host, SEC / host.name)
    EXPECTED.write_text(json.dumps(grades(replayed), indent=2) + "\n", encoding="utf-8")
    for rid, g in grades(replayed).items():
        print(f"{rid:28} {g['outcome']:12} fabricated={g['fabricated']} backed={g['backed']}")
    print(f"wrote {OUT.relative_to(ROOT)} from {run_id}")


def check(run_dir: Path) -> None:
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    got = grades(h.read_results(run_dir))
    wrong = {k for k in expected.keys() | got.keys() if expected.get(k) != got.get(k)}
    for k in sorted(wrong):
        print(f"{k}: expected {expected.get(k)}, got {got.get(k)}")
    if wrong:
        sys.exit(f"eval smoke: {len(wrong)} of {len(expected)} items differ from expected.json")
    print(f"eval smoke: {len(got)} items as expected")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", help="Build the fixture from this saved run id.")
    mode.add_argument("--check", type=Path, help="Check a replayed run directory.")
    args = parser.parse_args()
    if args.run:
        build(args.run)
    else:
        check(args.check)


if __name__ == "__main__":
    main()
