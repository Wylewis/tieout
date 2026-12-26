"""The eval harness: resuming, retries, the spend cap, the held-out gate, the judge, and one run
of the real orchestrator on recorded SEC data. No model is called: scripted models only."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.settings import ModelSettings

from tests.helpers import company_facts
from tieout.agent.backends import Backend
from tieout.agent.orchestrator import Orchestrator
from tieout.agent.schema import Answer, DraftAnswer, DraftFigure, FigureCheck, RunCost
from tieout.config import Settings
from tieout.errors import ConfigError
from tieout.evals.financebench import Evidence, FilingMapping, FinanceBenchItem
from tieout.evals.grading import Oracle
from tieout.evals.harness import (
    EvalItem,
    EvalRunner,
    RunConfig,
    Services,
    check_held_out,
    financebench_eval_items,
    log_final,
    open_run,
    read_results,
    retryable,
    run_spend,
    select,
)
from tieout.evals.xbrl_set import MILLION_TOL, Gold, GoldInput, XbrlItem, lock_path, split_path
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.sec.models import parse_company_facts
from tieout.verify.tieout import TieOutChecker

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"
APPLE_REVENUE_2024 = Decimal(391_035_000_000)

pytestmark = pytest.mark.anyio


def gold(value: Decimal = APPLE_REVENUE_2024) -> Gold:
    return Gold(
        value=value,
        unit="USD",
        tolerance=MILLION_TOL,
        expression="a",
        inputs=[
            GoldInput(
                ticker="AAPL",
                metric="revenue",
                tag="us-gaap:Revenues",
                fy=2024,
                start=date(2023, 10, 1),
                end=date(2024, 9, 28),
                value=value,
                accn="0000320193-24-000123",
            )
        ],
    )


def xbrl_item(n: int, *, answerable: bool = True, ticker: str = "AAPL") -> EvalItem:
    x = XbrlItem(
        id=f"xbrl-{ticker.lower()}-lookup{n}-en",
        question_id=f"xbrl-{ticker.lower()}-lookup{n}",
        split="dev",
        lang="en",
        kind="lookup" if answerable else "missing",
        tickers=[ticker],
        question=f"What was Apple's revenue for fiscal 2024? ({n}) Answer in USD millions.",
        answerable=answerable,
        gold=gold() if answerable else None,
    )
    return EvalItem(x.id, "tieout-xbrl", "en", x.kind, ticker, x.question, answerable, xbrl=x)


def reply(
    text: str | None = "$391,035 million", *, usd: str = "0", error: str | None = None
) -> Answer:
    """What the orchestrator would return: a verified figure, or an error."""
    draft = None
    figures = []
    if text is not None and error is None:
        draft = DraftAnswer(
            answer="Revenue was {f1}.", figures=[DraftFigure(id="f1", text=text, key=True)]
        )
        figures = [
            FigureCheck(
                id="f1", text=text, key=True, status="verified_xbrl", reason="match", message=""
            )
        ]
    return Answer(
        question="?",
        lang="en",
        model="test",
        text="Revenue was ...",
        abstained=False,
        draft=draft,
        figures=figures,
        cost=RunCost(requests=2, usd=Decimal(usd)),
        error=error,
    )


@dataclass
class FakeOrchestrator:
    """Answers each question with the next of its replies, and records the questions asked."""

    replies: dict[str, list[Answer]]
    asked: list[str] = field(default_factory=list)

    async def ask(self, question: str) -> Answer:
        self.asked.append(question)
        queue = self.replies[question]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def config(items: list[EvalItem], **overrides: Any) -> RunConfig:
    base: dict[str, Any] = {
        "run_id": "run",
        "dataset": "tieout-xbrl",
        "split": "dev",
        "model": "test:scripted",
        "verify": True,
        "calc": True,
        "judge_model": "",
        "retrieval_mode": "bm25",
        "item_ids": [i.id for i in items],
        "data": "hash",
        "max_usd": Decimal(1),
        "max_usd_per_question": Decimal("0.05"),
        "concurrency": 2,
    }
    return RunConfig(**(base | overrides))


def backend(*, priced: bool = False, model: FunctionModel | None = None) -> Backend:
    def never(_: list[ModelMessage], __: AgentInfo) -> ModelResponse:
        raise AssertionError("no model call expected")

    return Backend(
        "test:scripted",
        model or FunctionModel(never, model_name="scripted"),
        ModelSettings(),
        priced=priced,
        free=not priced,
    )


@dataclass
class Rig:
    tmp: Path
    sleeps: list[float] = field(default_factory=list)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def runner(
        self,
        cfg: RunConfig,
        fake: FakeOrchestrator | None = None,
        *,
        priced: bool = False,
        judge: Backend | None = None,
    ) -> EvalRunner:
        run_dir, _ = open_run(cfg, self.tmp / "runs")
        services = Services(*(cast(Any, None) for _ in range(4)))
        runner = EvalRunner(
            cfg,
            backend=backend(priced=priced),
            services=services,
            oracle=Oracle({}),
            judge=judge,
            run_dir=run_dir,
            sleep=self.sleep,
        )
        if fake is not None:
            runner.orchestrator = cast(Orchestrator, fake)
        return runner


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


# --------------------------------------------------------------------------------------------
# Running, resuming, retrying
# --------------------------------------------------------------------------------------------


async def test_a_run_grades_every_item_and_a_resumed_run_asks_nothing_again(rig: Rig) -> None:
    items = [xbrl_item(1), xbrl_item(2), xbrl_item(3, answerable=False)]
    fake = FakeOrchestrator({i.question: [reply()] for i in items})
    outcome = await rig.runner(config(items), fake).run(items)
    assert outcome.stopped is None
    assert {r.id: r.grade.outcome for r in outcome.results.values()} == {
        items[0].id: "right",
        items[1].id: "right",
        items[2].id: "answered_unanswerable",
    }
    assert outcome.results[items[0].id].statuses == ["verified_xbrl"]
    assert len(fake.asked) == 3

    again = FakeOrchestrator({i.question: [reply()] for i in items})
    resumed = await rig.runner(config(items), again).run(items)
    assert again.asked == []
    assert resumed.results.keys() == outcome.results.keys()


async def test_errors_are_kept_and_rerun_only_when_asked(rig: Rig) -> None:
    items = [xbrl_item(1), xbrl_item(2)]
    failing = reply(error="UsageLimitExceeded: the cost limit was reached", usd="0.05")
    fake = FakeOrchestrator({items[0].question: [reply()], items[1].question: [failing]})
    first = await rig.runner(config(items), fake).run(items)
    assert first.results[items[1].id].grade.outcome == "error"
    assert first.results[items[1].id].attempts == 1  # a budget stop is not retried

    again = FakeOrchestrator({items[1].question: [reply(usd="0.01")]})
    second = await rig.runner(config(items), again).run(items, retry_errors=True)
    assert again.asked == [items[1].question]
    assert second.results[items[1].id].grade.outcome == "right"
    assert run_spend(second.run_dir) == Decimal("0.06")  # the failed attempt still cost money


async def test_rate_limits_and_overloads_are_retried_with_backoff(rig: Rig) -> None:
    items = [xbrl_item(1)]
    overloaded = reply(error="ModelHTTPError: status_code: 529, model_name: m, body: overloaded")
    limited = reply(error="ModelHTTPError: status_code: 429, model_name: m, body: rate_limit")
    fake = FakeOrchestrator({items[0].question: [overloaded, limited, reply()]})
    outcome = await rig.runner(config(items), fake).run(items)
    result = outcome.results[items[0].id]
    assert (result.grade.outcome, result.attempts) == ("right", 3)
    assert rig.sleeps == [5.0, 10.0]


async def test_the_spend_cap_stops_new_questions_before_it_can_be_passed(rig: Rig) -> None:
    items = [xbrl_item(n) for n in range(1, 5)]
    fake = FakeOrchestrator({i.question: [reply(usd="0.04")] for i in items})
    cfg = config(items, max_usd=Decimal("0.12"), concurrency=1)
    outcome = await rig.runner(cfg, fake, priced=True).run(items)
    # $0 + 0.05 fits, $0.04 + 0.05 fits, $0.08 + 0.05 does not
    assert len(outcome.results) == 2
    assert outcome.spent == Decimal("0.08")
    assert outcome.stopped is not None
    assert outcome.stopped.startswith("spend cap")


async def test_a_question_that_does_not_fit_yet_waits_for_the_running_ones(rig: Rig) -> None:
    items = [xbrl_item(n) for n in range(1, 4)]
    fake = FakeOrchestrator({i.question: [reply(usd="0.01")] for i in items})
    cfg = config(items, max_usd=Decimal("0.08"), concurrency=3)  # one $0.05 reserve at a time
    outcome = await rig.runner(cfg, fake, priced=True).run(items)
    assert len(outcome.results) == 3
    assert outcome.stopped is None
    assert outcome.spent == Decimal("0.03")


@pytest.mark.parametrize(
    ("error", "retried"),
    [
        ("_HTTPModelOverloadedError: status_code: 529, model_name: m, body: {}", True),
        ("ModelRateLimitError: Rate limited.", True),
        ("ModelConnectionError: Connection error.", True),
        ("_HTTPModelQuotaExceededError: status_code: 400, body: credit balance is too low", False),
        ("UsageLimitExceeded: Exceeded the cost_limit of $0.10", False),
        ("ModelAuthenticationError: invalid x-api-key", False),
    ],
)
def test_which_errors_are_retried(error: str, retried: bool) -> None:
    assert retryable(error) is retried


async def test_a_priced_model_that_reports_no_cost_stops_the_run(rig: Rig) -> None:
    items = [xbrl_item(n) for n in range(1, 4)]
    unknown = reply().model_copy(update={"cost": RunCost(requests=2, usd=None)})
    fake = FakeOrchestrator({i.question: [unknown] for i in items})
    cfg = config(items, concurrency=1)
    outcome = await rig.runner(cfg, fake, priced=True).run(items)
    assert len(outcome.results) == 1
    assert outcome.stopped is not None
    assert "no price known" in outcome.stopped


async def test_a_free_model_is_not_capped(rig: Rig) -> None:
    items = [xbrl_item(n) for n in range(1, 4)]
    fake = FakeOrchestrator({i.question: [reply()] for i in items})
    outcome = await rig.runner(config(items, max_usd=Decimal(0)), fake).run(items)
    assert len(outcome.results) == 3


# --------------------------------------------------------------------------------------------
# Setup rules
# --------------------------------------------------------------------------------------------


def test_the_test_split_needs_final_and_an_unchanged_file(tmp_path: Path) -> None:
    items = [xbrl_item(1)]
    check_held_out(config(items))  # dev: no conditions
    with pytest.raises(ConfigError, match="--final"):
        check_held_out(config(items, split="test"))
    split_path("test", tmp_path).write_text("{}\n")
    lock_path(tmp_path).write_text("0" * 64 + "\n")
    with pytest.raises(ConfigError, match=r"no longer matches"):
        check_held_out(config(items, split="test", final=True), root=tmp_path)


def test_a_resumed_run_keeps_its_setup_but_may_change_its_budget(tmp_path: Path) -> None:
    items = [xbrl_item(1)]
    _, resumed = open_run(config(items), tmp_path)
    assert not resumed
    _, resumed = open_run(config(items, max_usd=Decimal(5), concurrency=4), tmp_path)
    assert resumed
    with pytest.raises(ConfigError, match="model"):
        open_run(config(items, model="anthropic:claude-sonnet-5-5"), tmp_path)


def test_final_runs_are_appended_to_the_log(tmp_path: Path) -> None:
    log = tmp_path / "final-runs.jsonl"
    cfg = config([xbrl_item(1)], split="test", final=True)
    log_final("started", cfg, log)
    log_final("finished", cfg, log, accuracy=0.5)
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert [e["event"] for e in entries] == ["started", "finished"]
    assert entries[1]["accuracy"] == 0.5
    assert entries[0]["items"] == 1


def test_a_limited_run_is_a_seeded_sample_in_dataset_order() -> None:
    items = [xbrl_item(n) for n in range(20)]
    sample = select(items, limit=5)
    assert sample == select(items, limit=5)
    assert len(sample) == 5
    assert sample == [i for i in items if i in sample]
    assert select(items, kinds=["missing"]) == []


def _fb(
    fb_id: str, doc: str, doc_type: str, question: str = "Q", ref: str = "A"
) -> FinanceBenchItem:
    return FinanceBenchItem(
        financebench_id=fb_id,
        company="3M",
        doc_name=doc,
        doc_type=doc_type,  # type: ignore[arg-type]
        doc_period=2023,
        question_type="domain-relevant",
        question_reasoning=None,
        question=question,
        answer=ref,
        justification=None,
        evidence=[Evidence(doc_name=doc, evidence_text="", evidence_page_num=0)],
    )


def _mapping(doc: str, filing_id: str | None) -> FilingMapping:
    return FilingMapping(
        doc_name=doc,
        company="3M",
        cik=66740,
        form="10-K",
        doc_period=2023,
        quarter=None,
        filing_id=filing_id,
        report_date=None,
        filed=None,
        how="test",
    )


def test_financebench_keeps_10k_and_10q_questions_found_on_edgar_less_errata() -> None:
    rows = [
        _fb("fb1", "3M_2023_10K", "10k"),
        _fb("fb2", "3M_2023Q2_10Q", "10q"),
        _fb("fb3", "3M_2023Q2_EARNINGS", "Earnings"),
        _fb("fb4", "3M_2022_10K", "10k"),  # not found on EDGAR
        _fb("fb5", "3M_2023_10K", "10k"),  # a known erratum
    ]
    mappings = {
        "3M_2023_10K": _mapping("3M_2023_10K", "66740:0000066740-24-000016"),
        "3M_2023Q2_10Q": _mapping("3M_2023Q2_10Q", "66740:0000066740-23-000058"),
        "3M_2023Q2_EARNINGS": _mapping("3M_2023Q2_EARNINGS", "66740:0000066740-23-000057"),
        "3M_2022_10K": _mapping("3M_2022_10K", None),
    }
    items = financebench_eval_items(rows, mappings, {"fb5": "wrong reference"})
    assert [(i.id, i.cluster, i.lang, i.answerable) for i in items] == [
        ("fb1", "3M", "en", True),
        ("fb2", "3M", "en", True),
    ]


# --------------------------------------------------------------------------------------------
# The judge
# --------------------------------------------------------------------------------------------


def judge_backend(correct: bool, calls: list[str]) -> Backend:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(str(messages[-1].parts[-1]))
        tool = info.output_tools[0].name
        return ModelResponse(parts=[ToolCallPart(tool, {"correct": correct, "reason": "Checked."})])

    return Backend(
        "test:judge",
        FunctionModel(respond, model_name="judge"),
        ModelSettings(),
        priced=False,
        free=True,
    )


async def test_a_financebench_answer_that_is_not_one_number_goes_to_the_judge(rig: Rig) -> None:
    fb = _fb(
        "fb1", "3M_2023_10K", "10k", "Is 3M's liquidity healthy?", "No: its quick ratio is 0.96."
    )
    item = EvalItem(
        "fb1", "financebench", "en", "domain-relevant", "3M", fb.question, True, financebench=fb
    )
    numeric = _fb("fb2", "3M_2023_10K", "10k", "What was capex (in USD millions)?", "$1577.00")
    item2 = EvalItem(
        "fb2",
        "financebench",
        "en",
        "metrics-generated",
        "3M",
        numeric.question,
        True,
        financebench=numeric,
    )
    fake = FakeOrchestrator(
        {fb.question: [reply("0.96")], numeric.question: [reply("$1,577 million")]}
    )
    calls: list[str] = []
    cfg = config(
        [item, item2], dataset="financebench", split="test", final=True, judge_model="test:judge"
    )
    outcome = await rig.runner(cfg, fake, judge=judge_backend(True, calls)).run([item, item2])
    judged, exact = outcome.results["fb1"].grade, outcome.results["fb2"].grade
    assert (judged.outcome, judged.graded_by, judged.note) == ("right", "judge", "Checked.")
    assert (exact.outcome, exact.graded_by) == ("right", "exact")
    assert len(calls) == 1  # the numeric answer was graded by code
    assert "Reference answer:" in calls[0]


# --------------------------------------------------------------------------------------------
# The real orchestrator, on recorded SEC data
# --------------------------------------------------------------------------------------------


@pytest.fixture
async def services() -> AsyncIterator[Services]:
    settings = Settings(
        _env_file=None, sec_user_agent="tieout-tests", cache_dir=FIXTURES, offline=True
    )
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        reader = SectionReader(api)
        yield Services(api, reader, FilingSearcher(reader, mode="bm25"), TieOutChecker(api, reader))


def scripted(figure_text: str, **source: str) -> FunctionModel:
    """Looks revenue up, then answers with `figure_text`, cited to `source` (default: XBRL)."""

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        turn = sum(isinstance(m, ModelResponse) for m in messages)
        if turn == 0:
            args = {"ticker": "AAPL", "concept": "revenue", "period": "FY2024"}
            return ModelResponse(parts=[ToolCallPart("get_xbrl_fact", args)])
        cited = source or {"entity": "AAPL", "concept": "revenue", "period": "FY2024"}
        figure = {"id": "f1", "text": figure_text, "key": True, **cited}
        return ModelResponse(
            parts=[
                ToolCallPart("submit_answer", {"answer": "Revenue was {f1}.", "figures": [figure]})
            ]
        )

    return FunctionModel(respond, model_name="scripted")


async def test_a_run_of_the_real_orchestrator_without_the_verifier_is_audited(
    tmp_path: Path, services: Services
) -> None:
    items = [xbrl_item(1)]
    cfg = config(items, verify=False)
    run_dir, _ = open_run(cfg, tmp_path)
    runner = EvalRunner(
        cfg,
        backend=backend(model=scripted("$391,035 million")),
        services=services,
        oracle=Oracle({"AAPL": await services.api.company_facts(320193)}),
        judge=None,
        run_dir=run_dir,
    )
    outcome = await runner.run(items)
    result = read_results(run_dir)[items[0].id]
    assert outcome.stopped is None
    assert (result.grade.outcome, result.grade.fabricated, result.grade.backed) == ("right", 0, 1)
    assert result.audited
    assert result.statuses == ["verified_xbrl"]
    assert [c.status for c in result.answer.figures] == [None]  # the answer itself was not checked
    assert result.answer.trace_path is not None
    assert await anyio.Path(result.answer.trace_path).is_file()


APPLE_10K = "320193:0000320193-26-000026"  # fiscal 2026, recorded in tests/fixtures/sec


@pytest.mark.parametrize(
    ("text", "filing_id", "fabricated"),
    [
        ("$416,161 million", APPLE_10K, 0),  # fiscal 2025 net sales, printed as a comparative
        ("$416,162 million", APPLE_10K, 1),  # printed nowhere
        ("$416,161 million", "789019:0001193125-26-436133", 1),  # another company: never read
    ],
)
async def test_the_oracle_grounds_figures_printed_in_a_cited_filing(
    tmp_path: Path, services: Services, text: str, filing_id: str, fabricated: int
) -> None:
    """With no XBRL value to compare (an empty companyfacts here) and not the gold, a figure the
    cited 10-K prints is not fabricated: the oracle reads the filing's numbers itself."""
    items = [xbrl_item(1)]
    cfg = config(items, verify=False)
    run_dir, _ = open_run(cfg, tmp_path)
    empty = parse_company_facts(company_facts(320193, "Apple Inc.", {}))
    runner = EvalRunner(
        cfg,
        backend=backend(model=scripted(text, entity="AAPL", filing_id=filing_id)),
        services=services,
        oracle=Oracle({"AAPL": empty}),
        judge=None,
        run_dir=run_dir,
    )
    await runner.run(items)
    assert read_results(run_dir)[items[0].id].grade.fabricated == fabricated
