"""Eval runs: the items of a dataset split through the agent, each graded as it finishes.

A run lives in `<cache>/evals/runs/<run_id>/`: `config.json` (what is being run),
`results.jsonl` (one graded result per item, appended as each finishes, so a stopped run
resumes where it stopped) and `traces/` (each answer's JSONL trace and model messages, which
`replay:` can re-run without calling a model).

- Questions run concurrently, a bounded number at a time. The searcher runs one GPU model
  call at a time, so concurrency overlaps model latency, not local inference.
- Spend is capped. A question starts only while the money spent so far, plus its own cap for
  every question still running (this one included), stays within the run's cap; otherwise it
  waits for running questions to finish, and the run stops when none is left running. Each
  question's model calls stop at its own cap, so the run's cap can be passed by at most one
  model request per running question. Local models cost nothing and are not capped.
- Rate limits and overloads (HTTP 429, 5xx, 529, dropped connections) are retried with
  exponential backoff, on top of the Anthropic client's own retries.
- Test data is held out. A test split runs only with `final=True`, TieOut-XBRL's only while
  its file matches the hash it was locked with, and every final run is appended to
  `evals/final-runs.jsonl`, which is committed. FinanceBench has no dev split: it is all test.
- With the verifier off, the figures of each answer are tied out after the run, as an audit
  that changes nothing in the answer, so citation precision is measured for every
  configuration.
"""

from __future__ import annotations

import csv
import json
import random
import re
import subprocess
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import anyio
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import ModelResponse

from tieout import __version__
from tieout.agent.backends import Backend
from tieout.agent.orchestrator import AskOptions, Orchestrator
from tieout.agent.schema import Answer
from tieout.agent.trace import response_usd
from tieout.agent.verifier import check_draft
from tieout.config import Settings
from tieout.errors import ConfigError, NotFoundError, TieOutError
from tieout.evals import financebench
from tieout.evals.financebench import FinanceBenchItem
from tieout.evals.grading import (
    JUDGE_INSTRUCTIONS,
    Grade,
    Oracle,
    Printed,
    Verdict,
    cited_documents,
    grade_abstention,
    grade_financebench,
    grade_xbrl,
    judge_prompt,
    numeric_reference,
)
from tieout.evals.xbrl_set import DATA_DIR, Split, XbrlItem, held_out_intact, read_items
from tieout.evals.xbrl_set import file_hash as xbrl_file_hash
from tieout.evals.xbrl_set import split_path as xbrl_split_path
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.edgar import EdgarApi, parse_filing_id
from tieout.verify.quantity import Lang
from tieout.verify.tieout import Status, TieOutChecker

Dataset = Literal["tieout-xbrl", "financebench"]
DATASETS: tuple[Dataset, ...] = ("tieout-xbrl", "financebench")
FINAL_LOG = Path("evals/final-runs.jsonl")
EXCLUSIONS_PATH = Path("evals/data/financebench_exclusions.csv")
JUDGE_MODEL = "anthropic:claude-haiku-5-5"
JUDGE_RESERVE = Decimal("0.01")  # set aside per FinanceBench question for the judge's call
RETRY_ATTEMPTS = 4
RETRY_BASE_SECONDS = 5.0
SAMPLE_SEED = 2026
# pydantic-ai's error classes (the orchestrator writes "<class>: <message>"), and HTTP statuses.
# Not retried: authentication, quota (out of credits), bad requests, budget stops.
_RETRYABLE_RE = re.compile(
    r"\bModel(?:RateLimit|Overloaded|Server|Timeout|Connection|Unavailable)Error\b"
    r"|status_code: (?:429|5\d\d)\b|overloaded_error|rate_limit_error",
)


# --------------------------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalItem:
    id: str
    dataset: Dataset
    lang: Lang
    kind: str  # TieOut-XBRL kind, or FinanceBench question type
    cluster: str  # the company: questions about one company are resampled together
    question: str
    answerable: bool
    xbrl: XbrlItem | None = None
    financebench: FinanceBenchItem | None = None


def xbrl_eval_items(split: Split, root: Path = DATA_DIR) -> list[EvalItem]:
    return [
        EvalItem(
            id=i.id,
            dataset="tieout-xbrl",
            lang=i.lang,
            kind=i.kind,
            cluster=i.tickers[0],
            question=i.question,
            answerable=i.answerable,
            xbrl=i,
        )
        for i in read_items(split, root)
    ]


def read_exclusions(path: Path = EXCLUSIONS_PATH) -> dict[str, str]:
    """FinanceBench ids left out of every run, and why (known errata)."""
    with path.open(encoding="utf-8", newline="") as f:
        return {row["financebench_id"]: row["reason"] for row in csv.DictReader(f)}


def financebench_eval_items(
    rows: Sequence[FinanceBenchItem],
    mappings: dict[str, financebench.FilingMapping],
    exclusions: dict[str, str],
) -> list[EvalItem]:
    """Questions about a 10-K or 10-Q found on EDGAR, less the known errata.

    The agent gets the question as written, as a user would ask it: it finds the filing itself.
    """
    out = []
    for r in rows:
        mapped = mappings.get(r.doc_name)
        if r.doc_type not in {"10k", "10q"} or mapped is None or mapped.filing_id is None:
            continue
        if r.financebench_id in exclusions:
            continue
        out.append(
            EvalItem(
                id=r.financebench_id,
                dataset="financebench",
                lang="en",
                kind=r.question_type,
                cluster=r.company,
                question=r.question,
                answerable=True,
                financebench=r,
            )
        )
    return out


def load_items(dataset: Dataset, split: str, cache_dir: Path) -> list[EvalItem]:
    if dataset == "tieout-xbrl":
        if split not in {"dev", "test"}:
            msg = f"tieout-xbrl has the splits dev and test, not {split!r}"
            raise ConfigError(msg)
        return xbrl_eval_items("dev" if split == "dev" else "test")
    if split != "test":
        msg = "financebench has no dev split: every question is held out (use --split test)"
        raise ConfigError(msg)
    return financebench_eval_items(
        financebench.load(cache_dir), financebench.read_mappings(), read_exclusions()
    )


def select(
    items: Sequence[EvalItem],
    *,
    limit: int | None = None,
    kinds: Sequence[str] = (),
    langs: Sequence[str] = (),
    seed: int = SAMPLE_SEED,
) -> list[EvalItem]:
    """Filter by kind and language; `limit` takes a seeded random sample, kept in order."""
    chosen = [i for i in items if (not kinds or i.kind in kinds) and (not langs or i.lang in langs)]
    if limit is not None and limit < len(chosen):
        picked = set(random.Random(seed).sample(range(len(chosen)), limit))  # noqa: S311 - sampling, not security
        chosen = [item for n, item in enumerate(chosen) if n in picked]
    return chosen


async def build_oracle(api: EdgarApi, items: Sequence[EvalItem]) -> Oracle | None:
    """The fabricated-figure oracle over the companies TieOut-XBRL items ask about."""
    tickers = sorted({t for i in items if i.xbrl is not None for t in i.xbrl.tickers})
    if not tickers:
        return None
    return Oracle({t: await api.company_facts((await api.resolve(t)).cik) for t in tickers})


async def _read_printed(
    api: EdgarApi, cik: int, accession: str, exhibit: str | None
) -> Printed | None:
    """A cited filing's primary document (or exhibit) as printed numbers; None if missing."""
    try:
        filing = await api.filing(cik, accession)
        url: str | None = filing.primary_doc_url
        if exhibit is not None:
            docs = await api.filing_documents(filing)
            url = next((d.url for d in docs if d.doc_type.upper() == exhibit), None)
        return Printed.from_html(await api.document(url)) if url else None
    except TieOutError:
        return None


def data_hash(dataset: Dataset, split: str) -> str:
    """What the items were read from: the split file's hash, or FinanceBench's pinned revision."""
    if dataset == "tieout-xbrl":
        return xbrl_file_hash(xbrl_split_path("dev" if split == "dev" else "test"))
    return f"financebench@{financebench.REVISION}"


# --------------------------------------------------------------------------------------------
# Runs
# --------------------------------------------------------------------------------------------


class RunConfig(BaseModel):
    run_id: str
    dataset: Dataset
    split: str
    model: str
    verify: bool
    calc: bool
    judge_model: str
    retrieval_mode: str
    sec_pinned: bool = False  # SEC responses read from the cache whatever their age
    item_ids: list[str]
    data: str  # data_hash()
    final: bool = False
    max_usd: Decimal = Field(description="The whole run, model calls and judge.")
    max_usd_per_question: Decimal
    concurrency: int = Field(ge=1)
    version: str = __version__
    commit: str | None = None
    created: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def experiment(self) -> dict[str, object]:
        """What must not change when a run is resumed; budgets and concurrency may."""
        keys = (
            "dataset",
            "split",
            "model",
            "verify",
            "calc",
            "judge_model",
            "retrieval_mode",
            "item_ids",
            "data",
            "final",
        )
        return self.model_dump(mode="json", include=set(keys))


class ItemResult(BaseModel):
    id: str
    dataset: Dataset
    lang: Lang
    kind: str
    cluster: str
    answerable: bool
    grade: Grade
    answer: Answer
    statuses: list[Status | None] | None = None  # tie-out of the declared figures used
    audited: bool = False  # statuses from an audit after the run: the verifier was off
    judge_usd: Decimal | None = None
    attempts: int = 1
    finished: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def usd(self) -> Decimal | None:
        if self.answer.cost.usd is None:
            return None
        return self.answer.cost.usd + (self.judge_usd or Decimal(0))


def plan_run(
    dataset: Dataset,
    split: str,
    *,
    model: str,
    verify: bool,
    calc: bool,
    settings: Settings,
    limit: int | None = None,
    kinds: Sequence[str] = (),
    langs: Sequence[str] = (),
    run_id: str | None = None,
    judge_model: str = JUDGE_MODEL,
    final: bool = False,
    max_usd: Decimal,
    max_usd_per_question: Decimal | None = None,
    concurrency: int = 2,
) -> tuple[list[EvalItem], RunConfig]:
    """The items to run and the run's configuration; refuses a test split without `final`."""
    items = select(
        load_items(dataset, split, settings.cache_dir), limit=limit, kinds=kinds, langs=langs
    )
    config = RunConfig(
        run_id=run_id or default_run_id(model, dataset, split, verify=verify, calc=calc),
        dataset=dataset,
        split=split,
        model=model,
        verify=verify,
        calc=calc,
        judge_model=judge_model if dataset == "financebench" else "",
        retrieval_mode=settings.retrieval_mode,
        sec_pinned=settings.sec_pinned,
        item_ids=[i.id for i in items],
        data=data_hash(dataset, split),
        final=final,
        max_usd=max_usd,
        max_usd_per_question=max_usd_per_question or settings.max_usd_per_question,
        concurrency=concurrency,
        commit=git_commit(),
    )
    check_held_out(config)
    return items, config


def runs_dir(cache_dir: Path) -> Path:
    return cache_dir / "evals" / "runs"


def default_run_id(
    config_model: str, dataset: Dataset, split: str, *, verify: bool, calc: bool
) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    model = re.sub(r"[^a-z0-9.]+", "-", config_model.split(":", 1)[-1].lower()).strip("-")
    flags = ("" if verify else "-noverify") + ("" if calc else "-nocalc")
    return f"{stamp}-{dataset}-{split}-{model}{flags}"


def git_commit() -> str | None:
    """The commit the run's code came from, '+dirty' if it has uncommitted changes."""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607 - git from PATH, fixed args
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        # the final-run log aside: the runs themselves write it
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "-uno", "--", ":/", ":!/evals/final-runs.jsonl"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return head + ("+dirty" if dirty else "")


def _result_lines(run_dir: Path) -> list[ItemResult]:
    path = run_dir / "results.jsonl"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ItemResult.model_validate_json(line) for line in lines if line.strip()]


def read_results(run_dir: Path) -> dict[str, ItemResult]:
    """The latest result of each item (a retried error is appended again)."""
    return {r.id: r for r in _result_lines(run_dir)}


def run_spend(run_dir: Path) -> Decimal:
    """What the run's recorded attempts cost, retried ones included."""
    return sum((r.usd or Decimal(0) for r in _result_lines(run_dir)), Decimal(0))


def read_config(run_dir: Path) -> RunConfig:
    path = run_dir / "config.json"
    if not path.exists():
        msg = f"no eval run at {run_dir}"
        raise ConfigError(msg)
    return RunConfig.model_validate_json(path.read_text(encoding="utf-8"))


def open_run(config: RunConfig, root: Path) -> tuple[Path, bool]:
    """Create the run's directory, or check a stopped run is resumed unchanged. (dir, resumed)"""
    run_dir = root / config.run_id
    path = run_dir / "config.json"
    if path.exists():
        saved = read_config(run_dir)
        if saved.experiment() != config.experiment():
            changed = sorted(
                k for k, v in config.experiment().items() if saved.experiment().get(k) != v
            )
            msg = (
                f"run {config.run_id} exists with a different setup ({', '.join(changed)}): "
                "resume it unchanged or start a new run id"
            )
            raise ConfigError(msg)
        return run_dir, True
    run_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(config.model_dump_json(indent=1), encoding="utf-8")
    return run_dir, False


def check_held_out(config: RunConfig, *, root: Path = DATA_DIR) -> None:
    """Refuse a test split without `final`, and a locked test split that changed."""
    if config.split != "test":
        return
    if not config.final:
        msg = (
            "the test split is held out: it runs only with --final, once per configuration, "
            "and every final run is logged in evals/final-runs.jsonl"
        )
        raise ConfigError(msg)
    if config.dataset == "tieout-xbrl" and not held_out_intact(root):
        msg = "evals/data/tieout_xbrl/test.jsonl no longer matches test.sha256: refusing to run"
        raise ConfigError(msg)


def log_final(event: str, config: RunConfig, path: Path = FINAL_LOG, **extra: object) -> None:
    """Append one line to the committed log of final (test split) runs."""
    entry = {
        "event": event,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": config.run_id,
        "dataset": config.dataset,
        "split": config.split,
        "model": config.model,
        "verify": config.verify,
        "calc": config.calc,
        "items": len(config.item_ids),
        "commit": config.commit,
        **extra,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def retryable(error: str | None) -> bool:
    return error is not None and bool(_RETRYABLE_RE.search(error))


@dataclass
class Services:
    api: EdgarApi
    reader: SectionReader
    searcher: FilingSearcher
    checker: TieOutChecker


Sleep = Callable[[float], Awaitable[None]]
Progress = Callable[[ItemResult, int, int], None]


@dataclass
class RunOutcome:
    run_dir: Path
    results: dict[str, ItemResult]
    spent: Decimal
    stopped: str | None  # why items were left unrun, or None when every item has a result


class EvalRunner:
    """Runs the items of one configuration; resumable through `results.jsonl`."""

    def __init__(
        self,
        config: RunConfig,
        *,
        backend: Backend,
        services: Services,
        oracle: Oracle | None,
        judge: Backend | None,
        run_dir: Path,
        sleep: Sleep = anyio.sleep,
        progress: Progress | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.services = services
        self.oracle = oracle
        self.run_dir = run_dir
        self.sleep = sleep
        self.progress = progress
        self.orchestrator = Orchestrator(
            backend,
            api=services.api,
            reader=services.reader,
            searcher=services.searcher,
            checker=services.checker,
            options=AskOptions(
                verify=config.verify,
                calc=config.calc,
                max_usd=config.max_usd_per_question,
                trace_dir=run_dir / "traces",
            ),
        )
        self.judge: Agent[None, Verdict] | None = None
        self.judge_priced = False
        if judge is not None:
            self.judge = Agent(
                judge.model,
                output_type=Verdict,
                instructions=JUDGE_INSTRUCTIONS,
                model_settings=judge.settings,
            )
            self.judge_priced = not judge.free
        self.spent = Decimal(0)
        self.running = 0
        self.done = 0
        self._finished = anyio.Condition()  # notified each time a question finishes
        self.unpriced = False  # a priced model returned no cost: the cap cannot be enforced
        self._printed: dict[tuple[str, str | None], Printed | None] = {}

    # -- budget ---------------------------------------------------------------------------

    def _reserve(self) -> Decimal:
        judge = JUDGE_RESERVE if self.config.dataset == "financebench" and self.judge_priced else 0
        return self.config.max_usd_per_question + judge

    def _capped(self) -> bool:
        return self.backend.priced or self.judge_priced

    def _fits(self, extra: int) -> bool:
        """Whether `extra` more questions fit next to those running, at their own caps."""
        if not self._capped():
            return True
        if self.unpriced:
            return False
        reserved = (self.running + extra) * self._reserve()
        return self.spent + reserved <= self.config.max_usd

    def _charge(self, usd: Decimal | None, *, priced: bool) -> None:
        if usd is not None:
            self.spent += usd
        elif priced:
            self.unpriced = True

    # -- one item -------------------------------------------------------------------------

    async def _ask(self, item: EvalItem) -> tuple[Answer, int]:
        attempts = 0
        while True:
            attempts += 1
            try:
                answer = await self.orchestrator.ask(item.question)
            except (TieOutError, OSError) as err:  # SEC or network down before any verdict
                answer = Answer(
                    question=item.question,
                    lang=item.lang,
                    model=self.backend.spec,
                    text="",
                    abstained=False,
                    error=f"{type(err).__name__}: {err}",
                )
            self._charge(answer.cost.usd, priced=self.backend.priced)
            again = retryable(answer.error) and attempts < RETRY_ATTEMPTS and self._fits(0)
            if not again:
                return answer, attempts
            await self.sleep(RETRY_BASE_SECONDS * 2 ** (attempts - 1))

    async def _statuses(self, answer: Answer) -> tuple[list[Status | None] | None, bool]:
        """The tie-out status of each declared figure the answer uses; (statuses, audited)."""
        draft = answer.draft
        if draft is None or draft.abstain or answer.abstained or answer.error is not None:
            return None, False
        if self.config.verify:
            return [c.status for c in answer.figures], False
        try:
            report = await check_draft(draft, answer.lang, self.services.checker)
        except TieOutError:
            return None, False
        return [c.status for c in report.checks], True

    async def _verdict(
        self, fb: FinanceBenchItem, answer: Answer
    ) -> tuple[Verdict, Decimal | None]:
        if self.judge is None:
            msg = "FinanceBench needs a judge model for answers that are not one number"
            raise ConfigError(msg)
        attempts = 0
        while True:
            attempts += 1
            try:
                run = await self.judge.run(judge_prompt(fb.question, fb.answer, answer.text))
            except AgentRunError as err:
                if attempts < RETRY_ATTEMPTS and retryable(f"{type(err).__name__}: {err}"):
                    await self.sleep(RETRY_BASE_SECONDS * 2 ** (attempts - 1))
                    continue
                raise
            prices = [response_usd(m) for m in run.new_messages() if isinstance(m, ModelResponse)]
            known = [p for p in prices if p is not None]
            usd = sum(known, Decimal(0)) if len(known) == len(prices) else None
            return run.output, usd

    async def _printed_in(self, item: XbrlItem, answer: Answer) -> list[Printed]:
        """Numbers printed in the cited filings of the item's companies, for the oracle."""
        cited = cited_documents(answer)
        if not cited:
            return []
        api = self.services.api
        ciks = {(await api.resolve(t)).cik for t in item.tickers}
        out = []
        for filing_id, exhibit in cited:
            try:
                cik, accession = parse_filing_id(filing_id)
            except NotFoundError:
                continue
            if cik not in ciks:
                continue
            key = (filing_id, exhibit)
            if key not in self._printed:
                self._printed[key] = await _read_printed(api, cik, accession, exhibit)
            if (printed := self._printed[key]) is not None:
                out.append(printed)
        return out

    async def _grade(
        self, item: EvalItem, answer: Answer, statuses: list[Status | None] | None
    ) -> tuple[Grade, Decimal | None]:
        if item.xbrl is not None:
            if self.oracle is None:
                msg = "TieOut-XBRL needs the fabricated-figure oracle"
                raise ConfigError(msg)
            grade = grade_xbrl(item.xbrl, answer, self.oracle, statuses)
            if grade.fabricated:  # read the cited filings only when XBRL leaves a figure bare
                printed = await self._printed_in(item.xbrl, answer)
                if printed:
                    grade = grade_xbrl(item.xbrl, answer, self.oracle, statuses, printed)
            return grade, None
        fb = item.financebench
        if fb is None:
            msg = f"{item.id}: no source item to grade against"
            raise ConfigError(msg)
        needs_judge = (
            grade_abstention(True, answer) is None
            and numeric_reference(fb.question, fb.answer) is None
        )
        if not needs_judge:
            return grade_financebench(fb.question, fb.answer, answer, statuses), None
        try:
            verdict, usd = await self._verdict(fb, answer)
        except AgentRunError as err:
            note = f"judge failed: {type(err).__name__}: {err}"[:300]
            return Grade(outcome="error", correct=False, close=False, note=note), None
        self._charge(usd, priced=self.judge_priced)
        return grade_financebench(fb.question, fb.answer, answer, statuses, verdict), usd

    async def _one(self, item: EvalItem, total: int) -> None:
        try:
            answer, attempts = await self._ask(item)
            statuses, audited = await self._statuses(answer)
            grade, judge_usd = await self._grade(item, answer, statuses)
            result = ItemResult(
                id=item.id,
                dataset=item.dataset,
                lang=item.lang,
                kind=item.kind,
                cluster=item.cluster,
                answerable=item.answerable,
                grade=grade,
                answer=answer,
                statuses=statuses,
                audited=audited,
                judge_usd=judge_usd,
                attempts=attempts,
            )
            with (self.run_dir / "results.jsonl").open("a", encoding="utf-8") as f:
                f.write(result.model_dump_json() + "\n")
            self.done += 1
            if self.progress is not None:
                self.progress(result, self.done, total)
        finally:
            self.running -= 1
            async with self._finished:
                self._finished.notify_all()

    # -- the run --------------------------------------------------------------------------

    async def run(self, items: Sequence[EvalItem], *, retry_errors: bool = False) -> RunOutcome:
        previous = read_results(self.run_dir)
        self.spent = run_spend(self.run_dir)
        todo = [
            i
            for i in items
            if i.id not in previous or (retry_errors and previous[i.id].grade.outcome == "error")
        ]
        self.done = len(items) - len(todo)
        stopped: str | None = None
        slots = anyio.Semaphore(self.config.concurrency)

        async def guarded(item: EvalItem) -> None:
            try:
                await self._one(item, len(items))
            finally:
                slots.release()

        async with anyio.create_task_group() as tg:
            for item in todo:
                await slots.acquire()
                async with self._finished:  # wait for running questions to free their reserve
                    while not self._fits(1) and self.running > 0:
                        await self._finished.wait()
                if not self._fits(1):
                    slots.release()
                    stopped = (
                        f"no price known for {self.backend.spec}: the spend cap cannot be kept"
                        if self.unpriced
                        else f"spend cap: ${self.spent:.4f} spent of ${self.config.max_usd}; "
                        f"the next question may cost up to ${self._reserve()}"
                    )
                    break
                self.running += 1
                tg.start_soon(guarded, item)
        results = read_results(self.run_dir)
        left = sum(i.id not in results for i in items)
        if stopped is None and left:
            stopped = f"{left} items have no result"
        return RunOutcome(self.run_dir, results, self.spent, stopped if left else None)
