"""The CI eval smoke as a test: ten recorded dev answers, replayed offline, grade as recorded.

The fixture is built by `scripts/build_eval_smoke.py` from a real run (Claude Haiku 5.5,
verifier on); CI also replays it through the CLI. A change that alters what the tools return,
how answers are verified or how they are graded shows up here as a changed grade.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from tieout.agent.backends import build_backend
from tieout.config import Settings
from tieout.evals.harness import EvalRunner, Services, build_oracle, open_run, plan_run
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.verify.tieout import TieOutChecker

SMOKE = Path(__file__).resolve().parents[1] / "fixtures" / "eval-smoke"

pytestmark = pytest.mark.anyio


async def test_a_recorded_dev_run_replays_offline_to_the_same_grades(tmp_path: Path) -> None:
    expected = json.loads((SMOKE / "expected.json").read_text(encoding="utf-8"))
    settings = Settings(
        _env_file=None,
        sec_user_agent="tieout-tests",
        cache_dir=SMOKE / "sec",
        offline=True,
        retrieval_mode="bm25",
    )
    items, config = plan_run(
        "tieout-xbrl",
        "dev",
        model=f"replay:{SMOKE / 'traces'}",
        verify=True,  # as recorded
        calc=True,
        settings=settings,
        limit=len(expected),
        max_usd=Decimal(0),
    )
    run_dir, _ = open_run(config, tmp_path)
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        reader = SectionReader(api)
        runner = EvalRunner(
            config,
            backend=build_backend(config.model, settings),
            services=Services(
                api, reader, FilingSearcher(reader, mode="bm25"), TieOutChecker(api, reader)
            ),
            oracle=await build_oracle(api, items),
            judge=None,
            run_dir=run_dir,
        )
        outcome = await runner.run(items)
    got = {
        rid: {
            "outcome": r.grade.outcome,
            "fabricated": r.grade.fabricated,
            "backed": r.grade.backed,
            "statuses": r.statuses,
            "repaired": r.answer.repaired,
        }
        for rid, r in sorted(outcome.results.items())
    }
    assert got == expected
    assert outcome.spent == 0
