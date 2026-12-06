"""Command line for the SEC tools: `tieout filings | fact | frame | section`.

Each command prints a short human summary; `--json` prints the full result, which is the same
model an agent receives through MCP. Misses exit with status 1 and print the hints.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

import typer
from pydantic import BaseModel

from tieout import __version__
from tieout.config import Settings, get_settings
from tieout.errors import NotFoundError, TieOutError
from tieout.filings.search import FilingSearchResult, search_filings
from tieout.filings.sections import SectionPage, SectionReader
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.xbrl.facts import SelectionPolicy, XbrlFactResult, get_xbrl_fact
from tieout.xbrl.frames import FrameResult, get_frame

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
