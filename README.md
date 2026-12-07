# TieOut

An SEC filings analyst agent that ties out every number it states to its source.

TieOut answers questions about US-listed companies from their 10-K, 10-Q and 8-K filings. Every
figure in an answer is checked against SEC XBRL data or the exact filing text and labeled
**verified in XBRL**, **found only in text** or **unverifiable**. When it can't back the figure
that answers the question, it abstains instead of guessing.

> **Status: Phase 2 of 6 done (in review).** The SEC data layer, the exact calculator, the
> tie-out verifier and the MCP server work and are checked on real filings of ten companies;
> the agent and the evaluations come next. See [`docs/STATE.md`](docs/STATE.md) for what is
> done and how it was checked.

## What works today

```bash
uv sync
cp .env.example .env   # then put your name and email in SEC_USER_AGENT (SEC requires it)

uv run tieout filings AAPL --form 10-K --limit 3
uv run tieout fact AAPL revenue FY2024
uv run tieout frame revenue CY2024 -t AAPL -t MSFT -t GOOGL
uv run tieout section <filing_id from the first command> "MD&A"
```

Companies are named by ticker or by CIK; a CIK also reaches registrants without a ticker,
such as Exxon Mobil Corp (`34088`), whose history stayed there when the XOM ticker moved to a
new holding company in 2026.

- `filings`: a company's 10-K / 10-Q / 8-K filings, with ids the other commands accept.
- `fact`: one XBRL value for a fiscal period, with its exact dates, filing, accession number
  and source URL. Fiscal periods are resolved from the filings' own dates, not from SEC's
  `fy` field (which describes the filing, not the period).
- `frame`: one concept across companies for a calendar period.
- `section`: one Item of a filing (or an exhibit such as `EX-99.1`) as text, with tables as
  Markdown.

All requests respect SEC's fair-access policy (declared User-Agent, at most 8 requests per
second) and are cached on disk; `--offline` uses the cache only.

## Tie-out

`tie_out` checks a figure as written against what the company reported, with no language model
in the loop:

| Claim | Verdict |
| --- | --- |
| "$391.0 billion", Apple revenue FY2024 | `verified_xbrl`: XBRL says 391,035,000,000, which agrees within $50 million (half a unit of the last digit shown) |
| "$394.9 billion", same | `unverifiable`, `contradicted` |
| "$391.0 billion", Apple revenue FY2023 | `unverifiable`, `period_mismatch`: that is FY2024's value |
| "$391,035", same as the first | `unverifiable`, `scale_mismatch` |
| "2.0%", Apple revenue growth FY2024, derived from the two years' revenue | `verified_xbrl`: recomputed from the reported values with `calculate` |
| "$391,035 million", citing only the 10-K | `found_in_text`: printed in the filing, no XBRL value to compare |

Figures may be written in English or Spanish ("391.035 millones de dólares", "391,0 mil
millones"). An XBRL disagreement is final: the filing text never turns a wrong-year figure into
`found_in_text`.

## MCP server

`tieout-mcp` exposes six tools to any MCP client: `search_filings`, `get_section`,
`get_xbrl_fact`, `get_frame`, `calculate` and `tie_out`. Claude Code picks it up from the
committed [`.mcp.json`](.mcp.json) when the project is opened (it asks once to approve it);
elsewhere:

```bash
claude mcp add --transport stdio tieout -- uv run tieout-mcp
```

## How it is checked

- **Unit tests** on fakes and synthetic filings that reproduce each known quirk.
- **Integration tests** on real SEC responses for ten companies, recorded once and replayed
  offline: reported figures, restatements and stock splits, sections of real 10-K / 10-Q /
  8-K filings.
- **Parser against SEC:** 646 inline XBRL values read from five real filings agree with SEC's
  own extraction of the same facts, at the precision each filing declares.
- **Item boundaries against edgartools:** 95.3% of 322 Items across 20 filings overlap at least
  90% ([report](docs/evidence/section-crosscheck.md)).
- **Adversarial tie-out set:** figures built from values ten companies reported, then altered
  (+/-1%, one tick, x1,000, sign, wrong year, another company). All 360 true figures verify and
  none of 3,409 altered ones do ([report](docs/evidence/tieout-adversarial.md)).

## Development

```bash
uv run pytest            # offline: unit tests and recorded SEC responses, no network
uv run pytest -m live    # a few checks against the real SEC API (needs .env)
uv run ruff check && uv run mypy
uv run python scripts/build_fixtures.py   # re-record tests/fixtures/sec (needs .env)
uv run python scripts/adversarial_report.py   # rewrite docs/evidence/tieout-adversarial.md
```

Design decisions and their reasons are in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## License

MIT. SEC EDGAR data is public domain.
