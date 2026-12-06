# TieOut

An SEC filings analyst agent that ties out every number it states to its source.

TieOut answers questions about US-listed companies from their 10-K, 10-Q and 8-K filings. Every
figure in an answer is checked against SEC XBRL data or the exact filing text and labeled
**verified in XBRL**, **found only in text** or **unverifiable**. When it can't back the figure
that answers the question, it abstains instead of guessing.

> **Status: Phase 1 of 6, in progress.** The SEC data layer and the lookup tools work and are
> tested offline; the agent, the MCP server and the evaluations come next. See
> [`docs/STATE.md`](docs/STATE.md) for what is done and how it was checked.

## What works today

```bash
uv sync
cp .env.example .env   # then put your name and email in SEC_USER_AGENT (SEC requires it)

uv run tieout filings AAPL --form 10-K --limit 3
uv run tieout fact AAPL revenue FY2024
uv run tieout frame revenue CY2024 -t AAPL -t MSFT -t GOOGL
uv run tieout section <filing_id from the first command> "MD&A"
```

- `filings`: a company's 10-K / 10-Q / 8-K filings, with ids the other commands accept.
- `fact`: one XBRL value for a fiscal period, with its exact dates, filing, accession number
  and source URL. Fiscal periods are resolved from the filings' own dates, not from SEC's
  `fy` field (which describes the filing, not the period).
- `frame`: one concept across companies for a calendar period.
- `section`: one Item of a filing (or an exhibit such as `EX-99.1`) as text, with tables as
  Markdown.

All requests respect SEC's fair-access policy (declared User-Agent, at most 8 requests per
second) and are cached on disk; `--offline` uses the cache only.

## Development

```bash
uv run pytest            # offline: fakes and synthetic filings, no network
uv run pytest -m live    # a few checks against the real SEC API (needs .env)
uv run ruff check && uv run mypy
```

Design decisions and their reasons are in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## License

MIT. SEC EDGAR data is public domain.
