"""Command line: `tieout ask` answers a question; `filings | fact | frame | section | search`
are the SEC tools on their own.

Each command prints a short human summary; `--json` prints the full result, which is the same
model an agent receives through MCP. Misses exit with status 1 and print the hints.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast

import typer
from pydantic import BaseModel

from tieout import __version__
from tieout.config import Settings, get_settings
from tieout.errors import NotFoundError, TieOutError
from tieout.filings.search import FilingSearchResult, search_filings
from tieout.filings.sections import SectionPage, SectionReader
from tieout.retrieval.search import FilingSearcher, FilingSearchHits
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.xbrl.facts import SelectionPolicy, XbrlFactResult, get_xbrl_fact
from tieout.xbrl.frames import FrameResult, get_frame

if TYPE_CHECKING:
    from tieout.agent.schema import Answer
    from tieout.evals.harness import ItemResult

app = typer.Typer(
    name="tieout",
    help="Query SEC filings and XBRL facts with full provenance.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


@dataclass
class _Options:
    offline: bool = False


_options = _Options()
JsonFlag = Annotated[bool, typer.Option("--json", help="Print the full result as JSON.")]


def make_client(settings: Settings) -> SecClient:
    """Factory kept separate so tests can swap in a fake SEC."""
    return SecClient(settings)


def _run[T: BaseModel](job: Callable[[EdgarApi], Awaitable[T]]) -> T:
    settings = get_settings()
    if _options.offline:
        settings = settings.model_copy(update={"offline": True})

    async def main() -> T:
        async with make_client(settings) as client:
            return await job(EdgarApi(client))

    try:
        return asyncio.run(main())
    except (TieOutError, ValueError) as err:
        typer.secho(f"error: {err}", err=True, fg=typer.colors.RED)
        if isinstance(err, NotFoundError):
            for hint in err.hints:
                typer.echo(f"hint: {hint}", err=True)
        raise typer.Exit(1) from None


def _miss(message: str | None, hints: list[str]) -> None:
    typer.secho(f"not found: {message or 'no value'}", err=True, fg=typer.colors.YELLOW)
    for hint in hints:
        typer.echo(f"hint: {hint}", err=True)
    raise typer.Exit(1)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit


@app.callback()
def main(
    offline: Annotated[
        bool, typer.Option("--offline", help="Use only the local cache; never call SEC.")
    ] = False,
    version: Annotated[  # handled eagerly by _show_version
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    _options.offline = offline


@app.command()
def filings(
    ticker: str,
    form: Annotated[str | None, typer.Option(help="10-K, 10-Q or 8-K.")] = None,
    year: Annotated[int | None, typer.Option(help="Year of the period covered.")] = None,
    amendments: Annotated[bool, typer.Option(help="Include /A amendments.")] = False,
    limit: int = 20,
    as_json: JsonFlag = False,
) -> None:
    """List a company's filings, newest first."""
    result: FilingSearchResult = _run(
        lambda api: search_filings(
            api, ticker, form, year, include_amendments=amendments, limit=limit
        )
    )
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    more = " (more match: raise --limit or filter by --form / --year)" if result.has_more else ""
    typer.echo(
        f"{result.company} ({result.ticker}, CIK {result.cik}): {len(result.filings)} filings{more}"
    )
    for f in result.filings:
        period = f.period_of_report.isoformat() if f.period_of_report else "-"
        typer.echo(f"  {f.filing_date}  {f.form:<7} period {period:<10}  {f.filing_id}")


@app.command()
def fact(
    ticker: str,
    concept: Annotated[str, typer.Argument(help="Metric (revenue) or concept (us-gaap:Assets).")],
    period: Annotated[str, typer.Argument(help="FY2024, Q2 2024, 2024-09-28 ...")],
    unit: Annotated[str | None, typer.Option(help="USD, USD/shares, shares ...")] = None,
    filing_id: Annotated[str | None, typer.Option(help="Only values from this filing.")] = None,
    original: Annotated[
        bool, typer.Option(help="Prefer the first reported value over later restatements.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Look up one XBRL fact for a company's fiscal period."""
    policy: SelectionPolicy = "original" if original else "latest"
    result: XbrlFactResult = _run(
        lambda api: get_xbrl_fact(
            api, ticker, concept, period, unit=unit, filing_id=filing_id, policy=policy
        )
    )
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
    if not result.found:
        _miss(result.message, result.hints)
    if as_json:
        return
    span = (
        f"{result.period_start}..{result.period_end}"
        if result.period_start
        else f"at {result.period_end}"
    )
    label = f"FY{result.fiscal_year} {result.fiscal_period}" if result.fiscal_year else "-"
    typer.echo(f"{result.entity_name} {result.requested_concept} {result.requested_period}")
    typer.echo(f"  {result.concept} = {result.value:,} {result.unit}")
    typer.echo(f"  period {span} ({label}); {result.form} filed {result.filed}")
    typer.echo(f"  filing {result.filing_id}")
    typer.echo(f"  source {result.source_url}")
    if result.selection:
        typer.echo(f"  rule   {result.selection}")


@app.command()
def frame(
    concept: Annotated[str, typer.Argument(help="Metric (revenue) or concept (us-gaap:Assets).")],
    period: Annotated[str, typer.Argument(help="CY2024, CY2024Q1, CY2024Q4I or a date.")],
    unit: Annotated[str | None, typer.Option(help="USD, USD/shares, shares ...")] = None,
    tickers: Annotated[
        list[str] | None, typer.Option("--ticker", "-t", help="Repeat to compare companies.")
    ] = None,
    limit: int = 20,
    as_json: JsonFlag = False,
) -> None:
    """Compare one concept across companies for a calendar period."""
    result: FrameResult = _run(
        lambda api: get_frame(api, concept, period, unit=unit, tickers=tickers, limit=limit)
    )
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
    if not result.found:
        _miss(result.message, result.hints)
    if as_json:
        return
    typer.echo(
        f"{result.requested_concept} {result.period} ({result.unit}): "
        f"{result.companies_reporting} companies reporting"
    )
    for row in result.rows:
        name = row.ticker or f"CIK {row.cik}"
        typer.echo(f"  {name:<8} {row.value:>22,}  {row.entity_name}  [{row.concept}]")
    for hint in result.hints:
        typer.echo(f"hint: {hint}", err=True)


@app.command()
def section(
    filing_id: Annotated[str, typer.Argument(help="CIK:ACCESSION from `tieout filings`.")],
    item: Annotated[str, typer.Argument(help="Item 7, MD&A, Risk Factors, 2.02, EX-99.1 ...")],
    page: int = 1,
    as_json: JsonFlag = False,
) -> None:
    """Print one Item (or exhibit) of a filing as text, tables as Markdown."""

    async def job(api: EdgarApi) -> SectionPage:
        return await SectionReader(api).get_section(filing_id, item, page)

    result = _run(job)
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(
        f"{result.company} {result.form} {result.item}: {result.title} "
        f"(page {result.page}/{result.total_pages})"
    )
    typer.echo(f"source {result.source_url}\n")
    typer.echo(result.text)


def _searcher(reader: SectionReader) -> FilingSearcher:
    settings = get_settings()
    return FilingSearcher(
        reader,
        mode=settings.retrieval_mode,
        embedder=settings.embedder,
        cache_dir=settings.cache_dir,
    )


@app.command()
def search(
    filing_id: Annotated[str, typer.Argument(help="CIK:ACCESSION from `tieout filings`.")],
    query: Annotated[str, typer.Argument(help="What to find: 'revenue by segment' ...")],
    k: Annotated[int, typer.Option("-k", help="How many passages or tables.")] = 5,
    as_json: JsonFlag = False,
) -> None:
    """The passages and tables of one filing that best match a query."""

    async def job(api: EdgarApi) -> FilingSearchHits:
        return await _searcher(SectionReader(api)).search(filing_id, query, k)

    result = _run(job)
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(f"{result.form} {result.filing_id}: {result.total_chunks} chunks ({result.mode})")
    for hit in result.hits:
        where = " / ".join(x for x in (hit.item, hit.title, hit.table_id) if x)
        typer.echo(f"\n[{hit.chunk_id}] {where} (score {hit.score:.3f})")
        typer.echo(hit.text[:600] + ("..." if len(hit.text) > 600 else ""))


def _cost_line(answer: Answer) -> str:
    c = answer.cost
    usd = "unpriced" if c.usd is None else f"${c.usd:.4f}"
    cached = f" ({c.cache_read_tokens:,} cached)" if c.cache_read_tokens else ""
    return (
        f"{answer.model}: {c.requests} requests, {c.tool_calls} tool calls, "
        f"{c.input_tokens:,} input tokens{cached}, {c.output_tokens:,} output, {usd}, "
        f"{answer.seconds:.1f} s"
    )


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="In English or Spanish.")],
    model: Annotated[
        str | None,
        typer.Option(help="provider:model, e.g. anthropic:claude-haiku-5-5 or ollama:qwen3.5:9b."),
    ] = None,
    verify: Annotated[
        bool, typer.Option("--verify/--no-verify", help="Tie out figures, repair, abstain.")
    ] = True,
    calc: Annotated[
        bool, typer.Option("--calc/--no-calc", help="Give the model the calculator.")
    ] = True,
    max_usd: Annotated[
        str | None, typer.Option(help="Stop once the model calls cost more than this (USD).")
    ] = None,
    trace: Annotated[bool, typer.Option(help="Write a JSONL trace to the cache.")] = True,
    as_json: JsonFlag = False,
) -> None:
    """Answer a question from SEC filings, with every figure tied out and cited."""
    try:
        from tieout.agent.backends import build_backend  # noqa: PLC0415 - agent extra
        from tieout.agent.orchestrator import AskOptions, Orchestrator  # noqa: PLC0415
        from tieout.agent.render import render_text  # noqa: PLC0415
    except ImportError:
        typer.secho("error: `ask` needs the agent extra: uv sync --extra agent", err=True)
        raise typer.Exit(1) from None
    from tieout.verify.tieout import TieOutChecker  # noqa: PLC0415

    settings = get_settings()
    try:
        budget = Decimal(max_usd) if max_usd else settings.max_usd_per_question
    except InvalidOperation:
        typer.secho(f"error: --max-usd {max_usd!r} is not a number", err=True)
        raise typer.Exit(2) from None
    options = AskOptions(
        verify=verify,
        calc=calc,
        max_usd=budget,
        trace_dir=settings.cache_dir / "traces" if trace else None,
    )

    async def job(api: EdgarApi) -> Answer:
        backend = build_backend(model or settings.model, settings)
        reader = SectionReader(api)
        orchestrator = Orchestrator(
            backend,
            api=api,
            reader=reader,
            searcher=_searcher(reader),
            checker=TieOutChecker(api, reader),
            options=options,
        )
        return await orchestrator.ask(question)

    answer = _run(job)
    if as_json:
        typer.echo(answer.model_dump_json(indent=2))
    else:
        typer.echo(render_text(answer))
        typer.echo("")
        typer.secho(_cost_line(answer), dim=True)
        if answer.trace_path:
            typer.secho(f"trace: {answer.trace_path}", dim=True)
    if answer.error:
        typer.secho(f"error: {answer.error}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1)


# --------------------------------------------------------------------------------------------
# tieout eval
# --------------------------------------------------------------------------------------------

eval_app = typer.Typer(
    help="Run the agent over an eval dataset, graded, and report metrics.", no_args_is_help=True
)
app.add_typer(eval_app, name="eval")


def _decimal(value: str, flag: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation:
        typer.secho(f"error: {flag} {value!r} is not a number", err=True)
        raise typer.Exit(2) from None


def _progress(result: ItemResult, done: int, total: int) -> None:
    usd = "unpriced" if result.usd is None else f"${result.usd:.4f}"
    seconds = f"{result.answer.seconds:.1f} s"
    typer.echo(f"[{done}/{total}] {result.id}  {result.grade.outcome}  {usd}  {seconds}")


@eval_app.command("run")
def eval_run(
    dataset: Annotated[str, typer.Option(help="tieout-xbrl or financebench.")] = "tieout-xbrl",
    split: Annotated[str, typer.Option(help="dev or test; test needs --final.")] = "dev",
    model: Annotated[str | None, typer.Option(help="provider:model; default TIEOUT_MODEL.")] = None,
    verify: Annotated[bool, typer.Option("--verify/--no-verify")] = True,
    calc: Annotated[bool, typer.Option("--calc/--no-calc")] = True,
    limit: Annotated[int | None, typer.Option(help="A seeded random sample of this size.")] = None,
    kind: Annotated[list[str] | None, typer.Option(help="Only this kind (repeat).")] = None,
    lang: Annotated[list[str] | None, typer.Option(help="Only this language (repeat).")] = None,
    concurrency: Annotated[int, typer.Option(min=1, max=16)] = 2,
    max_usd: Annotated[str, typer.Option(help="Cap for the whole run, in USD.")] = "1.00",
    max_usd_per_question: Annotated[str | None, typer.Option(help="Cap per question.")] = None,
    judge_model: Annotated[
        str, typer.Option(help="Grades FinanceBench answers that are not one number.")
    ] = "anthropic:claude-haiku-5-5",
    run_id: Annotated[str | None, typer.Option(help="Resume this run, or name a new one.")] = None,
    final: Annotated[bool, typer.Option(help="Run a held-out test split (logged).")] = False,
    retry_errors: Annotated[
        bool, typer.Option(help="On resume, rerun items that errored.")
    ] = False,
) -> None:
    """Answer and grade every item of a split; resumable, capped in spend."""
    try:
        from tieout.agent.backends import build_backend  # noqa: PLC0415 - agent extra
        from tieout.evals import harness as h  # noqa: PLC0415
        from tieout.evals.report import summarize, write_report  # noqa: PLC0415
    except ImportError:
        typer.secho("error: `eval` needs the agent extra: uv sync --extra agent", err=True)
        raise typer.Exit(1) from None
    from tieout.verify.tieout import TieOutChecker  # noqa: PLC0415

    settings = get_settings()
    if _options.offline:
        settings = settings.model_copy(update={"offline": True})
    if dataset not in h.DATASETS:
        typer.secho(f"error: --dataset must be one of {', '.join(h.DATASETS)}", err=True)
        raise typer.Exit(2)
    ds: h.Dataset = "tieout-xbrl" if dataset == "tieout-xbrl" else "financebench"
    spec = model or settings.model
    try:
        items, config = h.plan_run(
            ds,
            split,
            model=spec,
            verify=verify,
            calc=calc,
            settings=settings,
            limit=limit,
            kinds=kind or (),
            langs=lang or (),
            run_id=run_id,
            judge_model=judge_model,
            final=final,
            max_usd=_decimal(max_usd, "--max-usd"),
            max_usd_per_question=(
                _decimal(max_usd_per_question, "--max-usd-per-question")
                if max_usd_per_question
                else None
            ),
            concurrency=concurrency,
        )
        run_dir, resumed = h.open_run(config, h.runs_dir(settings.cache_dir))
    except TieOutError as err:
        typer.secho(f"error: {err}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None
    if not items:
        typer.secho("error: no items match", err=True)
        raise typer.Exit(1)
    if final:
        h.log_final("resumed" if resumed else "started", config)
    typer.echo(
        f"{'resuming' if resumed else 'starting'} {config.run_id}: {len(items)} items, "
        f"{spec}, cap ${config.max_usd} (${config.max_usd_per_question}/question)"
    )

    async def main() -> h.RunOutcome:
        async with make_client(settings) as client:
            api = EdgarApi(client)
            reader = SectionReader(api)
            runner = h.EvalRunner(
                config,
                backend=build_backend(spec, settings),
                services=h.Services(api, reader, _searcher(reader), TieOutChecker(api, reader)),
                oracle=await h.build_oracle(api, items),
                judge=build_backend(judge_model, settings) if ds == "financebench" else None,
                run_dir=run_dir,
                progress=_progress,
            )
            return await runner.run(items, retry_errors=retry_errors)

    try:
        outcome = asyncio.run(main())
    except TieOutError as err:
        typer.secho(f"error: {err}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None
    summary = summarize(config, outcome.results)
    typer.echo("")
    typer.echo(write_report(run_dir, summary))
    typer.echo(f"spent ${outcome.spent:.4f}; results in {run_dir}")
    if final:
        h.log_final(
            "stopped" if outcome.stopped else "finished",
            config,
            graded=summary.graded,
            accuracy=None if summary.accuracy is None else round(summary.accuracy.value, 4),
            usd=str(outcome.spent),
            reason=outcome.stopped,
        )
    if outcome.stopped:
        typer.secho(f"stopped: {outcome.stopped}", err=True, fg=typer.colors.YELLOW)
        raise typer.Exit(3)


@eval_app.command("report")
def eval_report(
    run_id: Annotated[str, typer.Argument(help="A run id under <cache>/evals/runs.")],
    against: Annotated[
        str | None, typer.Option(help="Another run on the same items: paired differences.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Recompute a run's metrics (metrics.json, report.md) and print them."""
    try:
        from tieout.evals import harness as h  # noqa: PLC0415 - agent extra
        from tieout.evals.report import (  # noqa: PLC0415
            compare,
            comparison_markdown,
            summarize,
            write_report,
        )
    except ImportError:
        typer.secho("error: `eval` needs the agent extra: uv sync --extra agent", err=True)
        raise typer.Exit(1) from None
    root = h.runs_dir(get_settings().cache_dir)
    try:
        config = h.read_config(root / run_id)
        results = h.read_results(root / run_id)
        other = (h.read_config(root / against), h.read_results(root / against)) if against else None
    except TieOutError as err:
        typer.secho(f"error: {err}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None
    if other is not None and other[0].data != config.data:
        # Item ids are reused across rebuilds of a set: a pair would compare different questions.
        typer.secho(
            f"error: {against} and {run_id} ran on different versions of the dataset; "
            "their items do not pair",
            err=True,
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)
    summary = summarize(config, results)
    text = write_report(root / run_id, summary)
    if as_json:
        typer.echo(summary.model_dump_json(indent=2))
    else:
        typer.echo(text)
    if other is not None:
        typer.echo(comparison_markdown(compare(other[1], results, (other[0].run_id, run_id))))


@eval_app.command("matrix")
def eval_matrix(
    run_ids: Annotated[
        list[str], typer.Argument(help="Runs of one split, under <cache>/evals/runs.")
    ],
    out: Annotated[
        Path | None, typer.Option(help="Also write the markdown here (docs/evidence/...).")
    ] = None,
    plot: Annotated[
        Path | None,
        typer.Option(help="Write the Pareto plot as <plot>-light/-dark .svg and .png."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option(help="Leave out every question about this company (ticker; repeat)."),
    ] = None,
    kind: Annotated[
        list[str] | None, typer.Option(help="Only this kind of question (repeat).")
    ] = None,
    shared: Annotated[
        bool, typer.Option("--shared", help="Only the questions every run has (samples).")
    ] = False,
    judge_validated: Annotated[
        bool,
        typer.Option("--judge-validated", help="Show accuracy that counts a model judge's grades."),
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Runs side by side: metrics, paired ablation effects, the Pareto frontier."""
    try:
        from tieout.evals import harness as h  # noqa: PLC0415 - agent extra
        from tieout.evals.matrix import (  # noqa: PLC0415
            build_matrix,
            excluding,
            matrix_markdown,
            of_kinds,
        )
        from tieout.evals.matrix import shared as shared_items  # noqa: PLC0415
    except ImportError:
        typer.secho("error: `eval` needs the agent extra: uv sync --extra agent", err=True)
        raise typer.Exit(1) from None
    root = h.runs_dir(get_settings().cache_dir)
    try:
        runs = [(h.read_config(root / r), h.read_results(root / r)) for r in run_ids]
        if shared:
            runs = shared_items(runs)
        build_matrix(runs)  # refuses runs over different items before any are dropped
        if exclude:
            tickers: dict[str, list[str]] = {}
            if runs and runs[0][0].dataset == "tieout-xbrl":
                from tieout.evals.xbrl_set import Split, read_items  # noqa: PLC0415

                split = cast("Split", runs[0][0].split)  # dev or test: the harness wrote it
                tickers = {i.id: i.tickers for i in read_items(split)}
            runs = excluding(runs, exclude, tickers)
        if kind:
            runs = of_kinds(runs, kind)
        matrix = build_matrix(runs, exclude or (), kind or (), judge_validated=judge_validated)
    except TieOutError as err:
        typer.secho(f"error: {err}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None
    text = matrix_markdown(matrix)
    typer.echo(matrix.model_dump_json(indent=2) if as_json else text)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    if plot is not None:
        try:
            from tieout.evals.pareto import plot_pareto  # noqa: PLC0415 - plots extra
        except ImportError:
            typer.secho("error: --plot needs the plots extra: uv sync --extra plots", err=True)
            raise typer.Exit(1) from None
        for path in plot_pareto(matrix, plot):
            typer.echo(f"wrote {path}")
