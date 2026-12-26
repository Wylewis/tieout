# State

Only what is done and checked. Each entry says how it was checked.

## Phase 6: demo, README, write-up (done)

Last updated: 2026-12-25.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| Recorded answers | 24 questions about 12 companies, fixed before asking and asked once each: 22 answered, 2 declined, $0.042 in total (decision 058) | `web/questions.json`, `web/public/answers.json`; `scripts/build_demo.py` |
| Review of those answers | Each read against the figures, periods and filing text it cites. 5 carry a note: one sentence with a figure in the wrong place, one right figure the verifier refused, three with the unit written twice | `web/review.json` |
| Demo page | Every figure with its status and a link to its source; the results; how to run it | `web/public`; checked in a browser at 1280, 1100, 760 and 375 px, light and dark: no console errors, no answer wider than the screen, and the 27 SEC links open |
| Minus signs in tables | Cells such as "-2%" are read (decision 059) | `tests/unit/test_numbers.py`; [adversarial set](evidence/tieout-adversarial.md) unchanged |
| Demo published | [tieout.botifyservice.workers.dev](https://tieout.botifyservice.workers.dev), a static Worker with no key and no server code | 2026-12-25: the five files served are byte for byte those in `web/public`, with the security headers; no console errors |
| README, Spanish summary, tool reference | What it does, results, how to run it, limitations | The three commands run on a clean clone on 2026-12-25, against the real SEC and Haiku; the offline eval command too |
| Write-up | Ten failures and why they happened | [writeup.md](writeup.md); counts and quotes checked against the saved runs |

### Pending

- **Judge validation** and **the unused key figure**, as listed under Phase 5.
- **Not started, optional in the plan:** a `forecast` tool, and the Contador project as an MCP tool.

## Phase 5: ablations, Pareto frontier, eval smoke in CI (done, merged)

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| Table units and Item 8 | The parser reads a table's units from header cells and from statements made once for the whole document, and joins statements printed under a later Item to Item 8 (decision 045) | `tests/unit/test_parse.py`, `tests/unit/test_numbers.py`; [section cross-check](evidence/section-crosscheck.md) (below) |
| Tie-out hints | A derivation that rescales its result or gives the opposite sign is named, so the repair round can fix it; what counts as a match is unchanged (decision 046) | `tests/unit/test_tieout.py`; [adversarial set](evidence/tieout-adversarial.md) unchanged |
| Fabricated-figure oracle | Also accepts a number printed in a filing the answer cites, read by its own reader (decision 047) | `tests/unit/test_grading.py`, `tests/integration/test_harness.py` |
| Eval smoke in CI | Ten recorded dev answers replayed through the CLI on every PR with SEC offline; any changed grade fails the build (decision 048) | `.github/workflows/ci.yml`, `tests/integration/test_eval_smoke.py` |
| `tieout eval matrix` | Configurations side by side with 95% intervals, paired effect of the verifier and of the calculator per model, Pareto frontier and its plot; `--exclude` a company, `--kind` of question (decision 049) | `tests/unit/test_matrix.py` |
| Pinned SEC data | Runs days apart read the same responses as each other and as the gold (decision 051) | `tests/unit/test_client.py` |
| Runs over the same items | `eval matrix` refuses runs that planned different items unless `--shared` keeps the ones they have in common (decision 055) | `tests/unit/test_matrix.py` |
| Untraced answers | Share of answers showing a number tie-out does not trace, in every report; defined after the first runs (decision 054) | `tests/unit/test_matrix.py` |
| Minus signs | A number typed into the prose after a hyphen is now caught; found on test, fixed after the last run (decision 056) | `tests/unit/test_agent_parts.py` |
| Set built as of a date | TieOut-XBRL ignores what was filed after 2026-12-07, so `scripts/build_xbrl_set.py --check` gives the committed set on any day (decision 057) | `tests/unit/test_xbrl_set.py`; `--check` on 2026-12-25: same as the committed set |
| Judge validation tool | A sheet of 40 judged FinanceBench answers to label by hand, and the judge's agreement with the labels | `tests/unit/test_labels.py` |

**Section cross-check.** Agreement with edgartools (word overlap of 0.9 or more) went from 307
to 304 of 322 Items with the parser change. Two are by design: NVIDIA prints its statements
under Item 15 and they now join Item 8, where edgartools leaves them in Item 15. The third is
Johnson & Johnson's Item 2, just under 0.9: its two tables of square feet now say "(in
thousands)", which their header cell states.

### Results (2026-12-24 and 2026-12-25)

All runs read the SEC responses cached on 2026-12-06 and 2026-12-07, with reranked retrieval.
Every held-out run is in `evals/final-runs.jsonl`; the reading of each failure is in the
[review](evidence/ablation-review.md).

- **Dev controls** (240 items, both parts on), before opening test: Haiku 5.5 98.8%
  [97.5, 100.0] (`control-haiku-dev-full`, $0.2454) and Sonnet 5.5 100.0% [98.8, 100.0]
  (`control-sonnet-dev-full`, $2.8551). The Haiku control showed two defects of the grader,
  fixed before any test run (decision 053); neither model, prompt nor verifier changed after it.
- **TieOut-XBRL test, version 2** (400 items, 25 companies, commit `55b1d79`, no errors;
  [table](evidence/ablation-tieout-xbrl.md)):

  | Configuration | Accuracy | Untraced answers | Cost of the run | p50 |
  | --- | --- | --- | --- | --- |
  | Haiku 5.5, full | 99.5% [98.8, 100.0] | 0.0% | $0.4109 | 6.0 s |
  | Haiku 5.5, no verifier | 98.2% [97.0, 99.2] | 7.2% | $0.3793 | 5.8 s |
  | Haiku 5.5, no calculator | 96.0% [93.2, 98.2] | 0.2% | $0.4052 | 5.2 s |
  | Sonnet 5.5, full | 100.0% [99.2, 100.0] | 0.0% | $5.0496 | 6.0 s |
  | Sonnet 5.5, no verifier | 99.8% [99.2, 100.0] | 2.2% | $4.9689 | 6.0 s |
  | Sonnet 5.5, no calculator | 100.0% [99.2, 100.0] | 0.0% | $4.7831 | 5.5 s |

  - Verifier, accuracy: Haiku +1.2 points [0.0, 2.5], Sonnet +0.2 [0.0, 0.8]. Calculator: Haiku
    +3.5 [1.0, 6.2], Sonnet 0.0.
  - Fabricated figures: 0 in five of the six. The 0.4% of Haiku without the verifier is one
    answer in a broken format whose amounts are the reported ones.
  - Without Chevron, Deere and Target, whose filings the parser changes were checked on
    (decision 045): verifier +0.9 [-0.3, 2.0], calculator +2.9 [0.6, 5.2] for Haiku
    ([table](evidence/ablation-tieout-xbrl-sensitivity.md)).
- **FinanceBench, Haiku 5.5** (125 questions, 31 companies, no errors;
  [tables](evidence/ablation-financebench.md)): on the 50 graded by code, 88% [77.3, 96.4] full,
  82% [70.6, 92.7] without the verifier, 92% [81.6, 100.0] without the calculator. On all 125,
  answers with an untraced number: 2.4%, 37.6% and 4.0%. $0.3005, $0.2477 and $0.2860.
- **qwen3.5:9b, a sample of 80 questions** (local, $0; 2026-12-25, commit `772e471`;
  [table](evidence/ablation-qwen-sample.md), decision 055): 47.5% [35.4, 59.0] full and 58.8%
  [47.5, 69.7] without the verifier; 5 and 2 errors; mean 76.9 s and 67.6 s a question.
  - Verifier, accuracy: -11.2 points [-21.2, -1.4] between the two runs, -7.5 [-15.4, -1.2]
    between the full run's first drafts and its final answers (decision 056, exploratory).
  - 26 of the 29 wrong answers of the full run show a verified input in the place of the result.
- **First drafts against final answers of the same run** (replayed, no model called; decision
  056, exploratory): Haiku 99.0% to 99.5%, +0.5 points [0.0, 1.2], 30 drafts sent back; Sonnet
  100.0% in both, 7 sent back. Part of the +1.2 between Haiku's two runs is therefore luck.
- **The thesis.** The verifier does not lower invented figures here, because neither Claude
  model invents them, and qwen shows two false numbers in 160 answers. It makes figures
  traceable, by a measure defined after the runs (decision 054). What it does to accuracy depends
  on the model: a little better for Haiku, nothing for Sonnet, worse for qwen, which cannot
  repair what it is told is wrong.

- **The cached SEC data was refreshed after the last run, by mistake** (decision 057): 40
  companyfacts, 155 lists of filings and the ticker table are no longer the copies the runs read.
  No result changes, but a new run does not pair with these: compare new runs with each other.

Test run on 2026-12-25: 652 passed, 4 live tests deselected.

### Pending (carried to Phase 6)

- **Judge validation:** 40 FinanceBench answers labeled by Diego
  (`scripts/judge_labels.py sheet` wrote them to the cache), to report the judge's agreement.
  Until then the 75 FinanceBench questions a model grades have no accuracy.
- **An unused key figure:** send the draft back when the figure marked as the answer is not in the
  sentence. With the verifier on it would have flagged 20 of qwen's 29 wrong answers and none of
  its 33 right ones, but it was found on test: measure it on dev first, both ways
  ([review](evidence/ablation-review.md)).
- **Not run:** Opus 5.5, for cost (decision 050), and qwen without the calculator, for time
  (decision 055).

## Phase 4: datasets, eval harness, baseline (done, merged)

Last updated: 2026-12-07.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| TieOut-XBRL | 40 companies, 8 questions each in English and Spanish (lookup, growth, margin, ratio, CAGR, change, cross-company, one to decline): dev 15 companies / 240 items, test 25 companies / 400 items. Gold from companyfacts by rules independent of `get_xbrl_fact`, in `Fraction`; a metric's tags name one quantity, and a year any of them reported with another value in any 10-K or 10-Q is dropped; test file locked by SHA-256 (decisions 037, 044). Version 2, rebuilt 2026-12-07 (below) | `tests/unit/test_xbrl_set.py` (fiscal-year naming with a slipped focus, disagreeing tags, a tag seen only as a prior-year column, restatements, a proxy statement, related quantities that are not aliases, gold math, the committed set and its lock); `scripts/build_xbrl_set.py --check` |
| FinanceBench items | The 127 questions about 10-K / 10-Q filings found on EDGAR less two errata: 125 questions, 31 companies, all held out (decision 040) | `tests/integration/test_harness.py` |
| Grading | By code at the precision asked, decreases read from the prose, within-1% apart; abstention outcomes; fabricated-figure oracle independent of the verifier; citation precision from tie-out, audited after the run when the verifier is off; FinanceBench by code or by a Haiku judge (decisions 038-040) | `tests/unit/test_grading.py` |
| Statistics | Ratio-of-sums metrics, 95% cluster bootstrap over companies, paired differences, rule of three at 0% / 100% (decision 041) | `tests/unit/test_stats.py` (synthetic data with known answers) |
| Harness | Resumable runs, bounded concurrency, spend cap reserved before a question starts, retries with backoff on rate limits and overloads, held-out gate and `evals/final-runs.jsonl` (decision 042); one GPU model call at a time in `search_filing` | `tests/integration/test_harness.py` (resume, retry, cap, waiting under the cap, gate, judge, the real orchestrator on recorded SEC data) |
| CLI | `tieout eval run` (dataset, split, model, ablations, `--limit`, `--kind`, `--lang`, caps, `--final`, `--retry-errors`) and `tieout eval report` (`metrics.json`, `report.md`, `--against` for paired differences, refused across versions of a set) | `tests/unit/test_cli_eval.py` |
| `get_xbrl_fact` aliases | `cash` is cash and cash equivalents only; `cash_and_restricted_cash` is its own metric; `revenue` takes utilities' total operating revenues (`RegulatedAndUnregulatedOperatingRevenue`) before contract revenue (decision 044) | `tests/unit/test_facts.py`; SEC fixtures re-recorded with `scripts/build_fixtures.py` (one new frame; `us-gaap:Cash` no longer kept) |

### Checks on real data (2026-12-07)

- **Smoke runs on Claude Haiku 5.5, verifier off** (10 seeded dev items, 7 companies, 5 English
  and 5 Spanish; [report](evidence/eval-smoke.md)):
  - First run: 7 right, 2 wrong, 1 rightly declined, $0.0100. Both wrong answers were the
    set's fault: Verizon's gold net income was the consolidated figure because its DEF 14A
    tags that value as `NetIncomeLoss`. Generator fixed, set rebuilt before any test run (4 dev
    and 3 test questions changed); the oracle's false "fabricated" for a rate computed from
    other reported values fixed too.
  - Second run, on the rebuilt set: 10 of 10 (accuracy 100.0%, 95% interval [70.0, 100.0]
    by the rule of three), no fabricated figure among 23, every declared figure backed by its own
    citation. $0.0089, so $0.0009 per question: 3.2 requests, 3.5 tool calls, 20,644 input
    tokens (18,648 read from the cache), 911 output tokens; latency p50 7.7 s, p90 39.3 s.
  - Ten items say little about accuracy; they size the runs.
- **Baseline: Claude Sonnet 5.5, verifier off, on version 1 of TieOut-XBRL** ([report and failure review](evidence/eval-baseline.md)):
  - Dev (240 items, 15 companies; run `baseline-sonnet-dev-noverify`): accuracy 99.2%
    [97.5, 100.0]; answerable 99.0% (208 of 210); every question to decline declined (30),
    none answerable declined; 2 of 572 figures fabricated per the oracle; citation precision
    99.1%. The two wrong answers are one rounding error in English and Spanish (PepsiCo's
    54.554% margin written as 54.5%). $2.8523, $0.0119 a question; p50 5.6 s.
  - Test, final run (400 items, 25 companies; `final-sonnet-test-noverify`, logged in
    `evals/final-runs.jsonl`): **accuracy 96.5% [92.5, 99.5]**, answerable 96.0% (336 of
    350); 50 of 50 declined rightly, none answerable declined; fabricated figures 0.7% (6 of
    884); citation precision 97.9% (855 of 873); no errors. $5.4081, $0.0135 a question;
    p50 5.9 s, p90 8.6 s.
  - **All 14 wrong test answers are defects of the set** (decision 043): seven questions whose
    gold is another quantity than the one asked (Chevron's and Target's cash, Duke Energy's
    revenue). The model gave the figures the filings report for the questions as worded, so
    against the filings it answered all 400 right. The six "fabricated" figures are correct
    ones the oracle cannot ground (printed in Chevron's 10-K, absent from companyfacts).
  - **What the review found for Phase 5:** TieOut-XBRL is at ceiling for Sonnet without the
    verifier, so the verifier's effect has to show on weaker models and FinanceBench. Of the
    18 test figures tie-out does not back, 9 are the agent's declarations (derivations that
    divide inputs by a million, decreases stated as magnitudes) and 9 are correct figures the
    filing parser misses (a scale stated outside the table's caption; statements filed under
    the last Item heading): with the verifier on, the second kind would turn right answers
    into abstentions.
- **TieOut-XBRL version 2** (rebuilt 2026-12-07 after the baseline, decision 044): the fixed
  rules, run offline on the same cached SEC data that reproduces version 1 byte for byte.
  2 dev questions changed (Merck's net income for 2022 and 2023 is dropped: `ProfitLoss`
  differs for those years in later reports) and 13 test questions (Chevron's, Target's and JPMorgan's
  cash, Duke Energy's revenue, ConocoPhillips' 2021 net income, and Coca-Cola's lookup, which
  now draws cash), each in both languages. Test lock: `b6c4a2a3...` (v1, the baseline's) to
  `ecb1fcb2...` (v2). The baseline's numbers are on version 1 and do not pair with runs on
  version 2.

Test run on 2026-12-07: 595 passed, 4 live tests deselected; line + branch coverage 92%.

### Pending (carried to Phase 5)

- **A baseline on version 2:** the Sonnet 5.5 no-verifier configuration of the Phase 5 matrix,
  run on version 2, is the baseline its other configurations pair with (decision 044).
- **Before Phase 5, on dev only:** tool guidance so derivations never rescale their inputs
  and decreases are declared with their sign; the parser's scale detection (header cells
  such as "(millions, except footnotes)", statement headings) and statements placed after
  the last Item; an oracle that also grounds figures printed in the cited filing.
- **FinanceBench runs:** none yet. Its filings are longer than XBRL lookups need, so a
  question will cost several times a TieOut-XBRL one; the first run will be a final run with
  its own cap.
- **Judge validation:** 40 FinanceBench answers labeled by Diego, to report the judge's
  agreement before its grades are used.
- **Phase 5 sizing**, from the costs measured here: a TieOut-XBRL test run is about $5.4 on
  Sonnet 5.5, $0.4 on Haiku 5.5 (smoke-run rate), about $11 on Opus 5.5 (twice Sonnet's
  prices), and $0 locally; the verifier adds a repair round where a figure fails.

### Known limitations

- **The oracle is lenient one way and strict the other.** Any value a company ever reported
  in companyfacts grounds a figure, so a real number from the wrong year or line counts as
  not fabricated (it is graded wrong). But a correct figure printed only in the filing's text,
  with no companyfacts value, counts as fabricated (six in the test baseline).
- **TieOut-XBRL asks what XBRL can answer.** Annual figures and their arithmetic only; no
  quarters, segments or text.
- **The spend cap can be passed by one model request** per running question: a question's own
  cap is checked after each response.

## Phase 3: retrieval and the agent (done, merged)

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
