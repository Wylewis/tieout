# TieOut

An SEC filings analyst agent that ties out every number it states to its source.

TieOut answers questions about US-listed companies from their 10-K, 10-Q and 8-K filings. Every
figure in an answer is checked against SEC XBRL data or the exact filing text and labeled
**verified in XBRL**, **found only in text** or **unverifiable**. When it can't back the figure
that answers the question, it abstains instead of guessing.

> **Status: Phase 5 of 6 done.** The SEC data layer, the exact calculator, the tie-out verifier,
> the MCP server, retrieval, the agent, the evals and the ablations are done
> ([results](#results)). The public demo is next. See [`docs/STATE.md`](docs/STATE.md) for what
> is done and how it was checked.

## Ask a question

```bash
uv sync --extra agent  # + --extra retrieval: reranked search (torch, two 0.6B models)
cp .env.example .env   # then put your name and email in SEC_USER_AGENT (SEC requires it)
ant auth login         # or set ANTHROPIC_API_KEY

uv run tieout ask "What was Apple's revenue growth in fiscal 2025?"
```

```text
Apple's revenue grew 6.4% [1] in fiscal 2025, from $391,035 million [2] in fiscal 2024 to
$416,161 million [3] in fiscal 2025.

Sources:
[1] 6.4%: verified in XBRL. calculated: pct_change(rev24, rev25); rev24 = 391,035,000,000,
    rev25 = 416,161,000,000
[2] $391,035 million: verified in XBRL. us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax,
    FY2024 (2023-10-01..2024-09-28), 10-K filed 2026-11-03 https://www.sec.gov/Archives/...
[3] $416,161 million: verified in XBRL. ...

anthropic:claude-haiku-5-5: 3 requests, 3 tool calls, 17,680 input tokens (11,177 cached),
914 output, $0.0014, 24.1 s
```

The model works with the tools below and submits its answer with every figure as a placeholder
declared apart, with its source. TieOut then ties out each figure (no model involved), sends
the problems back once, and abstains if a figure that answers the question is still not
backed. Questions in Spanish get answers in Spanish, with figures written in Spanish format by
code. `--model ollama:qwen3.5:9b` runs a local model through the same loop, far less reliably
([results](#results)): tie-out checks figures, not whether they answer the question.
`--no-verify` and
`--no-calc` are the ablations; every run leaves a JSONL trace with tokens, cost and latency.

## The tools on their own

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
up from the committed [`.mcp.json`](.mcp.json) when the project is opened (it asks once to
approve it); elsewhere:

```bash
claude mcp add --transport stdio tieout -- uv run tieout-mcp
```

## Evals

Two datasets, graded by code where an answer is a number:

- **TieOut-XBRL** (ours, in [`evals/data/tieout_xbrl`](evals/data/tieout_xbrl)): 320
  questions about 40 companies, each in English and Spanish: reported values, growth,
  margins, ratios, CAGR, changes, cross-company ratios, and one question per company to decline.
  Exact answers are computed from SEC companyfacts by rules independent of TieOut's own XBRL
  tool. Split by company into dev (15) and test (25); the test file is locked by hash and runs
  only as a logged final run.
- **FinanceBench** (125 of its 150 questions: those about a 10-K or 10-Q found on EDGAR, less
  two known errata), downloaded at run time and never committed (CC BY-NC).

```bash
uv run tieout eval run --split dev --limit 10 --no-verify   # capped: $1 a run, $0.10 a question
uv run tieout eval report <run_id> --against <other run_id> # paired differences
```

Metrics: accuracy, abstention (right and false), fabricated figures (an oracle independent of
the verifier), citation precision, errors, cost and latency, by language and question kind, with
95% intervals from a bootstrap over companies. A ten-question smoke run on Claude Haiku 5.5
costs about $0.0009 a question ([report](docs/evidence/eval-smoke.md)); it found and fixed a
bug in the set's gold rules before any test run.

### Results

TieOut-XBRL test, 400 questions about 25 companies, each configuration run once
([full table](docs/evidence/ablation-tieout-xbrl.md)):

| Configuration | Accuracy | Answers with an untraced number | Cost / question |
| --- | --- | --- | --- |
| Haiku 5.5, full | 99.5% [98.8, 100.0] | 0.0% | $0.0010 |
| Haiku 5.5, no verifier | 98.2% [97.0, 99.2] | 7.2% | $0.0010 |
| Haiku 5.5, no calculator | 96.0% [93.2, 98.2] | 0.2% | $0.0010 |
| Sonnet 5.5, full | 100.0% [99.2, 100.0] | 0.0% | $0.0126 |
| Sonnet 5.5, no verifier | 99.8% [99.2, 100.0] | 2.2% | $0.0124 |
| Sonnet 5.5, no calculator | 100.0% [99.2, 100.0] | 0.0% | $0.0120 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/evidence/ablation-tieout-xbrl-pareto-dark.png">
  <img alt="Accuracy against cost per question for the six configurations. Haiku 5.5 with verifier and calculator reaches 99.5% at $0.001; Sonnet 5.5 is between 99.8% and 100% at about $0.012." src="docs/evidence/ablation-tieout-xbrl-pareto-light.png" width="720">
</picture>

What they say, after reading every failure ([review](docs/evidence/ablation-review.md)):

- **The verifier did not lower invented figures, because neither Claude model invented any.**
  The project set out to show that it would; on these questions it cannot be shown.
- **It makes figures traceable.** On FinanceBench, answers with at least one number that has no
  traced source go from 37.6% to 2.4% with Haiku ([table](docs/evidence/ablation-financebench.md)).
  This measure was chosen after seeing the runs, and untraced does not mean false.
- **Its effect on accuracy is small:** +1.2 points [0.0, 2.5] for Haiku between two separate
  runs, and +0.5 [0.0, 1.2] between the first drafts and the final answers of the same run. It
  comes from fixing answers submitted in a broken format. For Sonnet it is zero.
- **The cheap model is enough here:** Haiku with both parts is half a point below Sonnet at a
  twelfth of the cost.

A small local model, qwen3.5:9b, ran on a seeded sample of 80 of those questions
([table](docs/evidence/ablation-qwen-sample.md), next to the Claude runs on the same 80):

| Configuration | Accuracy | Declined an answerable question | Answers with an untraced number |
| --- | --- | --- | --- |
| qwen3.5:9b, full | 47.5% [35.4, 59.0] | 11.0% | 1 of 80 |
| qwen3.5:9b, no verifier | 58.8% [47.5, 69.7] | 0.0% | 20.0% |

- **With a weak model the verifier costs accuracy.** Comparing the first drafts of the full run
  with its final answers, which leaves out the luck of two separate runs, it takes 7.5 points
  [1.2, 15.4]: asked to repair a figure, qwen more often lost a right answer (8) than fixed a bad
  one (2).
- **Verified is not the same as right.** 26 of qwen's 29 wrong answers with the verifier on give
  a true, verified amount in the place of the result: the net income where the margin was asked.
  In 24 of them the right result had been computed and declared, and was left out of the
  sentence.

On FinanceBench only the 50 questions graded by code have an accuracy: 88% [77.3, 96.4] for
Haiku with everything on. The rest wait for a person to validate the model judge. The first
baseline, on an earlier version of the set, is in its [own report](docs/evidence/eval-baseline.md).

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
- **Agent with a scripted model:** the whole loop on recorded SEC data, with the model's turns
  written in the test: a wrong figure caught and repaired, undeclared digits flagged, Spanish
  answers, the ablations, budget limits, replay. No test calls a model.
- **Evidence recall** on FinanceBench's 10-K and 10-Q questions: searching the right filing
  with the question, the evidence passage is in the top 10 for 75% of 164 passages with the
  reranker, 65% with embeddings alone and 27% with BM25
  ([report](docs/evidence/retrieval-recall.md)).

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
