# Tools, tie-out and MCP server

What the agent calls, and what any MCP client or a terminal can call without it. No model and no
key are needed here, only a name and an email for the SEC.

## From the terminal

```bash
uv sync
cp .env.example .env   # then put your name and email in SEC_USER_AGENT (SEC requires it)

uv run tieout filings AAPL --form 10-K --limit 3
uv run tieout fact AAPL revenue FY2024
uv run tieout frame revenue CY2024 -t AAPL -t MSFT -t GOOGL
uv run tieout section <filing_id from the first command> "MD&A"
uv run tieout search <filing_id> "revenue by reportable segment"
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
- `search`: the passages and tables of one filing that best match a query. With
  `uv sync --extra retrieval`, dense embeddings fused with BM25 and re-scored by a local
  cross-encoder; without it, BM25.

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

`tieout-mcp` exposes seven tools to any MCP client: `search_filings`, `get_section`,
`search_filing`, `get_xbrl_fact`, `get_frame`, `calculate` and `tie_out`. Claude Code picks it
up from the committed [`.mcp.json`](../.mcp.json) when the project is opened (it asks once to
approve it); elsewhere:

```bash
claude mcp add --transport stdio tieout -- uv run tieout-mcp
```
