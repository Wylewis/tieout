# State

Only what is done and checked. Each entry says how it was checked.

## Phase 3: retrieval and the agent (done, in review)

Last updated: 2026-12-07.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| Chunking | One filing's primary document and any Exhibit 13 cut along its Items; every table its own chunk (split by rows, header repeated) with the text that introduces it; prose cut at sentence ends near 1,600 characters | `tests/unit/test_retrieval.py` on a synthetic 10-K; 72 FinanceBench filings chunked (below) |
| `search_filing` | BM25 (figures kept whole, stemmed words), dense (Qwen3-Embedding-0.6B), reciprocal rank fusion, Qwen3-Reranker-0.6B (the default, `rerank`), all in float16 on a GPU; one numpy index per filing, embeddings cached on disk; BM25 alone without the retrieval extra | `tests/unit/test_retrieval.py` with stand-in encoder and reranker; MCP and agent tests on the recorded Apple 10-K; recall below |
| FinanceBench map | All 72 FinanceBench 10-K and 10-Q documents mapped to EDGAR accessions (`evals/data/financebench_filings.csv`) | The 9 accession numbers in FinanceBench's own links all agree; Johnson & Johnson's 52/53-week fiscal 2022 fixed |
| Evidence recall | Passages aligned to chunks by character 10-gram coverage, independent of retrieval; recall@1/3/5/10 and MRR per mode | `tests/unit/test_retrieval.py`; results below and in [`docs/evidence/retrieval-recall.md`](evidence/retrieval-recall.md) |
| Parser fix | Absolutely positioned divs on one line read as one block (General Mills' 2022 10-K) | `tests/unit/test_parse.py` (fails without the fix) |
| MCP `search_filing` | Seventh tool of `tieout-mcp`; descriptions and argument types shared with the agent (`tieout/tool_args.py`) | `tests/integration/test_mcp_server.py` (in-process and stdio) |
| Agent | `submit_answer` with placeholders and declared figures; tie-out of every figure; undeclared digits and wrong-language replies flagged; one repair round; abstention on an unbacked key figure; Spanish figures written by code; request, input and cost limits; JSONL traces and replay | `tests/integration/test_agent.py` (17 scripted runs on recorded SEC data: a wrong figure caught and repaired, kept wrong and abstained, undeclared digits, a computed figure, Spanish answers, both ablations, a tool error, the request limit, replay), `tests/unit/test_agent_parts.py` |
| Backends | `anthropic:` (`ant auth login` profile or `ANTHROPIC_API_KEY`), `ollama:`, `replay:` | Live runs below on Claude Haiku 5.5 and on `qwen3.5:9b` through Ollama; `replay:` in tests |
| CLI | `tieout ask` (`--model`, `--no-verify`, `--no-calc`, `--max-usd`, `--json`) and `tieout search` | `tests/integration/test_cli_ask.py` (replayed runs, offline) |

### Checks on real data (2026-12-07)

- **Evidence recall on FinanceBench** (`scripts/retrieval_recall.py`, local models, $0): 164
  evidence passages of 127 questions about 72 filings (31,844 chunks), all 164 aligned to EDGAR
  chunks. Searching the right filing with the question:

  | Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | Per query (M5 Pro) |
  | --- | --- | --- | --- | --- | --- | --- |
  | `bm25` | 7.9% | 17.1% | 22.6% | 26.8% | 0.154 | 2 ms |
  | `dense` | 24.4% | 40.2% | 50.0% | 64.6% | 0.362 | 59 ms |
  | `hybrid` | 18.9% | 36.0% | 43.9% | 54.3% | 0.310 | 52 ms |
  | `rerank` (default) | 28.7% | 55.5% | 61.6% | 75.0% | 0.433 | 6,803 ms |

  Fusion lost to dense alone: BM25 misses passages that use the filing's words ("total net
  sales") for the question's ("revenue"). The reranker's misses are mostly passages outside its
  pool of 30 (36 of 41). Decision 035. The first run, in float32, swapped on this 24 GB machine
  and was stopped after 3 of 72 filings; float16 fixed it (decision 034). Report:
  [`docs/evidence/retrieval-recall.md`](evidence/retrieval-recall.md).

- **Live agent runs on Claude Haiku 5.5** (`tieout ask`, 4 runs, $0.0059 in all):
  - "What was Apple's revenue growth in fiscal 2025?": 6.4%, $391,035 million and $416,161
    million, all three `verified_xbrl` (the growth recomputed from the reported values).
    3 requests, 17,680 input tokens (11,177 from the cache), $0.0014, 24 s.
  - Microsoft's fiscal 2025 net income and its growth, asked in Spanish, first version: read
    as Spanish, the model's "$88.136 mil millones" was 1,000 times too large and, after the
    repair round, its "101,832 millones" (English separators) 1,000 times too small. TieOut
    abstained: no wrong figure shown, but no answer either (5 requests, $0.0018). That led to
    decision 032.
  - Same question after the change: 101.832 and 88.136 millones de dolares and 15,5 %, all
    `verified_xbrl`, in Spanish format. 3 requests, $0.0013, 6.5 s.
  - The Apple question again after decision 036: the same three figures, all
    `verified_xbrl`. 3 requests, 3 tool calls, $0.0014, 5.6 s.
- **Live agent runs on `qwen3.5:9b`** (Ollama 7.6 GB, local, $0), the same Apple question:
  - First run: the right tools in the right order (both revenues from XBRL, the growth from
    `calculate`), then three `submit_answer` calls rejected because the derivation's inputs
    were a list and the schema wanted a mapping. The run stopped with no answer (6 requests,
    47 s). That led to decision 036, and showed failed runs reporting 0 tool calls (fixed).
  - Second run: the inputs list was right, but the computed figure lacked its `text` twice,
    so the model dropped it and answered "Apple's revenue growth in fiscal 2025 was $416.161
    billion": fiscal 2025 revenue, correctly tied out and `verified_xbrl`, given as the
    growth. 7 requests, 4 tool calls, 50 s. Tie-out checks that each figure is what the
    filings report, not that it answers the question; accuracy is graded in Phase 4.

Test run on 2026-12-07: 515 passed, 4 live tests deselected; line + branch coverage 92%
(`uv run pytest --cov=tieout --cov-branch`). The model-loading code of the dense encoder and
reranker is exercised by the recall script, not by the tests. CI installs the agent extra and
not the retrieval extra; the same suite passes in an environment without torch.

### Known limitations

- **A verified figure can still be the wrong answer.** Tie-out backs each figure against the
  filings; whether the figures answer the question is not checked (`qwen3.5:9b` gave a
  revenue as a growth rate, above). Phase 4 grades answers.
- **No accuracy numbers yet.** The live runs above are smoke tests. Accuracy, fabricated-figure
  rate and abstention on FinanceBench and the TieOut-XBRL set are Phase 4.
- **Repair is one round.** A model that repeats a wrong figure gets an abstention, by design.
- **Verifier details stay in English** inside a Spanish abstention (the lead-in is Spanish).
- **Positioned layouts** (General Mills 2022) have no structured tables, so a figure quoted
  from them is checked against the text without table units.
- **The per-request input limit** is checked on the provider's token count after a response,
  so the request that crosses it is billed.
- **Reranking is slow on a laptop:** 6.8 s per search on an M5 Pro, plus about 30 s to embed a
  filing the first time; on a CPU it would be far slower (`TIEOUT_RETRIEVAL_MODE=dense`).
- **Recall is measured within the right filing.** Picking the filing is the agent's job and
  is not part of these numbers; FinanceBench's earnings releases and 8-Ks are not in them yet.
- **Claude Code approval** of the project MCP server is still a manual step.

## Phase 2: calculator, tie-out, MCP server (done, merged)

Last updated: 2026-12-07.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| `calculate` | Exact `Decimal` arithmetic over an `ast` whitelist: numbers, variables, `+ - * / **`, `abs round min max sum avg pct_change cagr`. Literals read from the source text, never through float; limits on length, nodes, depth, exponent and magnitude; every operation recorded as a step | `tests/unit/test_calc.py`: attack strings (imports, attributes, subscripts, lambdas, huge exponents, deep nesting) rejected; Hypothesis: random expression trees agree with exact fractions within a rounding bound propagated per operation (also run with 20,000 examples) |
| Figure reader | `parse_quantity` reads "$391.0 billion", "(1,234)", "12.5%", "$6.08 per share", "391.035 millones de dólares", "1,2 billones" into a value, a unit and half a unit of the last digit shown. Bounds ("more than"), ranges and Spanish "M" are refused with a hint | `tests/unit/test_quantity.py` (68 tests, including a Hypothesis round trip of English and Spanish formatting) |
| `tie_out` | `verified_xbrl` / `found_in_text` / `unverifiable`, with a reason and the evidence. Agreement within half a unit of the last digit shown; an XBRL disagreement is final; near misses named (scale, sign, another period of the same shape, unit); text evidence must be at least as precise as the claim; derived figures recomputed from the reported inputs and given the weakest input status. No language model involved | `tests/unit/test_tieout.py` (one case per status and reason); the adversarial set below |
| Table units | Units read from the caption, the header rows, or the sentence that introduces a run of tables. A money table whose units the parser cannot find backs no figure of 1,000 or more | `tests/unit/test_parse.py`, `test_tieout.py`. Apple's 10-K: unscaled tables 21 of 53 before, 8 after (cover, contents, index, exhibits). Five fixture filings: 1 of 288 tables is a money table without units (Coca-Cola's derivatives table) |
| Fiscal calendar, revised | Periods named by their dates: fiscal years counted from the latest 10-K, quarters placed by how far they end before their fiscal year end; spans that end after their filing date ignored; built once per company | `tests/unit/test_periods.py` (Walmart-, NVIDIA-, Johnson & Johnson-shaped cases); 6 historic values in `tests/integration/test_sec_fixtures.py` |
| MCP server | `tieout-mcp` (MCP SDK 2.3, stdio): `search_filings`, `get_section`, `get_xbrl_fact`, `get_frame`, `calculate`, `tie_out`. Pydantic outputs (structured content), every parameter described, read-only annotations. "No value" is a result with hints; a request to fix is a tool error with hints | `tests/integration/test_mcp_server.py`: in-process client on the recorded fixtures, and a stdio session with `python -m tieout.mcp_server` |
| Claude Code registration | `.mcp.json` runs `uv run tieout-mcp` | Claude Code 2.1.335, `claude mcp list` in the repo: `tieout: uv run tieout-mcp - Pending approval`. The same command, started over stdio, listed the six tools and answered `tie_out` and `get_xbrl_fact` (manual run, 2026-12-07) |

### Checks on real data (2026-12-07)

- **Adversarial tie-out set** on the recorded fixtures (10 companies, 5 metrics, FY2023 and
  FY2024, English and Spanish): 360 of 360 true figures `verified_xbrl`; **0 of 3,409 altered
  figures `verified_xbrl`**. Every scale, sign, wrong-year, other-company and "billones" error
  gets its own reason. Of the +/-1% and one-tick alterations, 48 of 1,424 agree with the
  company's value for another period of the same shape and come back `period_mismatch`; the
  rest `contradicted`. Citing a 10-K instead of a concept: 29 of 29 printed figures found; 1 of
  29 +1% figures `found_in_text` by coincidence (see limitations); 0 rescaled figures found.
  Report: [`docs/evidence/tieout-adversarial.md`](evidence/tieout-adversarial.md), asserted by
  `tests/integration/test_tieout_adversarial.py`.
- **Fiscal calendar** on the ten companies: fiscal years are consecutive and increase with their
  end dates for all ten. Apple, Microsoft, Coca-Cola, JPMorgan, Johnson & Johnson, Amazon and
  Exxon get the same calendar as before the revision. Walmart (fiscal years before 2015), NVIDIA
  (2010-2014 and two 2010 quarters) and one Target quarter are corrected: their filings' own
  `fy`/`fp` disagree with how the companies name those periods.

Test run on 2026-12-07: 451 passed, 4 live tests deselected; line + branch coverage 97%
(`uv run pytest --cov=tieout --cov-branch`). No new live tests in this phase.

### Known limitations

- **Text evidence has no period.** `found_in_text` means the figure is printed in the cited
  filing at the precision shown, not that it is the right line or year. In the adversarial set,
  Coca-Cola's FY2024 diluted EPS +1% is $2.48, which its 10-K prints as FY2022 EPS. When a
  claim names a concept and period, XBRL decides and the text cannot override it.
- **Units the parser cannot connect to a table.** Such tables are read as printed. Money tables
  among them back no figure of 1,000 or more (a lost `found_in_text`, never a wrong one); other
  tables without units (store counts) are read as printed.
- **A change of fiscal year end** is not modeled. Fiscal years are counted in whole years back
  from the latest 10-K; a company that moved its year end would get approximate names for the
  years before the move. None of the ten fixture companies did.
- **Claude Code approval.** The project server waits for approval in Claude Code; calling the
  tools from a Claude Code session is still to be done by hand.
- **Transport.** The server runs over stdio. The demo's HTTP transport comes in Phase 6.

## Phase 1: SEC ingestion, cache, XBRL tools (done, merged)

Last updated: 2026-12-06.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| Project scaffold | uv project, Python 3.12, ruff, `mypy --strict`, pytest, pre-commit (ruff, mypy, gitleaks), CI workflow | `uv run ruff check`, `uv run mypy`: clean. CI green on GitHub (lint, types, tests, secret scan) |
| SEC client | Required User-Agent; 8 req/s limiter with no bursts; retries on 429/5xx with Retry-After; 403 and 404 never retried; SSRF guard (SEC hosts, https only) | `tests/unit/test_client.py`, `test_ratelimit.py` (100 calls on a fake clock: at most 8 in any one-second window, the 100th at 12.375 s) |
| Disk cache | gzip + sha256-checked entries; Archives kept forever, API 24 h, tickers 7 days, 404s remembered 24 h; offline mode raises on a miss | `tests/unit/test_cache.py`, `test_client.py` |
| EDGAR API | Ticker index; any CIK, listed or not; submissions with older pages fetched only when a lookup reaches them; filing index pages, companyfacts, companyconcept, frames | `tests/unit/test_edgar.py`, `test_successions.py` |
| `search_filings` | 10-K / 10-Q / 8-K by form and period year, amendments opt-in; stops at `limit` and reports `has_more` | `tests/unit/test_search.py`; on JPMorgan (72 older pages) the recorded run needed none of them |
| `get_xbrl_fact` | Fiscal periods from the filings' own dates (not `fy`/`fp`); alias map for ~28 metrics; restatement policy (`latest` / `original`); 10-K / 10-Q values preferred over proxy and 8-K XBRL; actionable hints on misses | `tests/unit/test_facts.py`, `test_periods.py`; 18 reported figures for 10 companies in `tests/integration` |
| `get_frame` | Cross-company values per calendar period; per-company concept priority; instant retry for balance-sheet items; ticker or CIK filter; hint to confirm figures with `get_xbrl_fact` | `tests/unit/test_frames.py`, `tests/integration` |
| Successor registrants | Misses on a successor (XOM since 2026-07-01) name its predecessor's CIK; values stay with the registrant that filed them | `tests/unit/test_successions.py`, `tests/integration` |
| Filing parser | Inline XBRL facts (scale, sign, formats, dimensions, hidden header facts); Item sections for 10-K, 10-Q parts and 8-K items; TOC and page-artifact removal; Items end at another Part's heading or the signatures; statement tables with split `$ ( ) %` cells and scale from captions; F-pages joined to Item 8 | `tests/unit/test_parse.py` on synthetic documents; real-filing checks below |
| `get_section` | Item by number, name or key (`MD&A`, `Part II Item 1A`, `I-2`, `2.02`), exhibits (`EX-99.1`), pagination at ~6k tokens without splitting tables | `tests/unit/test_sections.py`; Apple 10-K / 10-Q / 8-K, Microsoft 10-Q, Walmart and Coca-Cola 10-K in `tests/integration` |
| CLI | `tieout filings / fact / frame / section`, `--json`, `--offline` | `tests/unit/test_cli.py` |
| Real SEC fixtures | 45 responses recorded on 2026-12-06 (10 companies + Exxon's predecessor), trimmed, 1.8 MB on disk; public domain | `scripts/build_fixtures.py`; `tests/integration/test_sec_fixtures.py` runs them offline and asserts zero network requests |

### Checks on real data (2026-12-06)

- **Live SEC tests:** `uv run pytest -m live`: 4 passed (Apple and Microsoft FY2024 revenue,
  Apple 10-K sections, a revenue frame).
- **Reported figures:** 18 values for 10 companies, including fiscal years that end in
  January / February (Walmart, Target, NVIDIA) and split-adjusted EPS with the original kept as
  an alternative (NVIDIA, Walmart): all equal to the 10-K figures.
- **Parser vs SEC:** every non-dimensional inline XBRL value in 5 real filings that SEC's
  companyfacts also reports for the same filing and period: 646 values, 641 equal, 5 equal at
  the precision the filing declares (Walmart tags "$10.7 billion" in MD&A with
  `decimals="-8"`; SEC keeps 10,727,000,000). No disagreements.
- **Item boundaries vs edgartools 6.5.0:** latest 10-K and 10-Q of the 10 companies (20
  filings): 307 of 322 Items found by both parsers overlap at least 90% (95.3%; target 90%).
  Details: [`docs/evidence/section-crosscheck.md`](evidence/section-crosscheck.md).

Test run on 2026-12-06: 216 passed, 4 live tests deselected; line + branch coverage 97.8%
(`uv run pytest --cov=tieout`).

### Known limitations

- **Cross-reference 10-Ks.** JPMorgan and Exxon file the 10-K as a cross-reference index into
  an annual-report section: Items 7 and 8 hold only the page references, and JPMorgan's 10-Q
  has no Part I Items 1-2 headings at all. `get_section` returns what the filing labels; the
  full text is still in the document for the Phase 3 retrieval tool. edgartools handles these
  through the index; doing the same is a candidate for later.
- **Unnumbered Part I text** such as "Information about our Executive Officers" (Coca-Cola,
  Johnson & Johnson, Exxon) stays inside Item 4.
- **Frames** are SEC's choice of one value per company and can come from a proxy statement
  (JPMorgan FY2024 net income: 58,500,000,000 instead of 58,471,000,000). `get_frame` says so
  in its hints; tie-outs use `get_xbrl_fact`.
- **Successions** are a curated list (one entry: ExxonMobil). SEC's JSON does not link a
  successor to its predecessor.
