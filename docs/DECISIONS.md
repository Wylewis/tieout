# Decisions

Architecture decision records, newest last. Each one: the decision, the alternatives, and why.

## 001. Own SEC client and disk cache (2026-12-05)

**Decision.** A small async client (`httpx`) that every SEC request goes through, with its own
rate limiter, retry policy and on-disk cache.
**Alternatives.** `edgartools`, `sec-edgar-downloader`, `sec-api` (paid).
**Why.** TieOut's guarantees live in this layer: no request without a declared User-Agent,
never more than SEC's limit, every byte traceable to a URL, and an offline mode in which tests
and CI provably never touch the network. Libraries bring their own HTTP layers with their own
policies; wrapping them would mean trusting code we cannot pin down in tests.

## 002. 8 requests/second, no bursts, 403 not retried (2026-12-05)

**Decision.** A token bucket with capacity 1 at 8 req/s. 429 and 5xx are retried with
exponential backoff and `Retry-After`; 403 is not retried.
**Alternatives.** 10 req/s (SEC's published maximum); a larger bucket allowing bursts.
**Why.** SEC counts 10 req/s per user across all machines and blocks an IP for about ten
minutes when exceeded. A margin and no bursts mean a parallel eval run can't trip the limit.
SEC answers 403 both for a missing User-Agent and for rate blocks, and retrying a rate block
extends it.

## 003. Cache freshness by resource type (2026-12-05)

**Decision.** `/Archives/` documents never expire (filings are immutable once accepted);
`data.sec.gov` JSON expires after 24 hours; the ticker file after 7 days; a 404 is remembered
for 24 hours. Entries are gzip files with a sha256 check and atomic writes.
**Why.** Submissions and companyfacts change when a company files. Remembering 404s matters
because lookups try several concept aliases and most don't exist for a given company; without
it, every call would re-ask SEC for the same misses, and offline runs would fail on them.

## 004. Decimal end to end (2026-12-05)

**Decision.** All values are `Decimal`. JSON is parsed with `parse_float=Decimal`; inline XBRL
values are computed from the attributes (`scale` via `Decimal.scaleb`, `sign`), not from floats.
**Why.** A tie-out compares numbers exactly. Binary floats make `0.1 + 0.2 != 0.3` and would
turn exact matches into near misses that need tolerances, and tolerances inflate "verified".

## 005. `filing_id` is `CIK:ACCESSION` (2026-12-05)

**Decision.** Tools identify filings as `320193:0000320193-24-000123`.
**Alternatives.** The accession number alone.
**Why.** Archive URLs need the company's CIK, and the accession prefix is the filer agent's
CIK, not always the company's. A self-contained id means a model can pass it between tools
without a lookup table.

## 006. Fiscal periods come from the filings' own dates (2026-12-05)

**Decision.** A `FiscalCalendar` per company maps "FY2024" or "Q2 2024" to exact start/end
dates, taken from the current-period end date of each 10-K / 10-Q. Fiscal years with no
XBRL 10-K of their own (the first XBRL years) are inferred from the comparative columns of
later 10-Ks. Facts are then selected by exact dates.
**Alternatives.** Filter facts by the `fy` and `fp` fields of companyfacts.
**Why.** `fy`/`fp` describe the filing that reported a value, not the value's period: Apple's
FY2022 revenue appears with `fy=2024` in the FY2024 10-K's comparatives. Selecting by `fy`
returns the wrong year. Fiscal quarters work the same way; Q4 has no 10-Q, so it is reported
as missing with the hint to compute FY minus the nine-month value.
*Revised by 023:* the labels themselves now come from dates too.

## 007. Concept aliases in priority order (2026-12-05)

**Decision.** ~28 common metrics (revenue, net income, total assets ...) map to an ordered
list of us-gaap concepts; the first that has a value for the period wins.
**Why.** Companies tag the same line differently and switch over time (Apple moved from
`SalesRevenueNet` to `RevenueFromContractWithCustomerExcludingAssessedTax` with ASC 606). The
order encodes intent: total `Revenues` beats contract revenue when both exist.

## 008. Restatements: latest by default, original on request (2026-12-05)

**Decision.** When filings report different values for the same period, `get_xbrl_fact`
returns the most recently filed one (`policy="latest"`) and lists the others as alternatives;
`policy="original"` returns the first reported value.
**Why.** Questions usually mean the current view of a period, but a question about "what the
10-K said" needs the original. Returning the alternatives lets the agent and the tie-out step
see the restatement instead of silently picking one.

## 009. Own HTML / inline XBRL parser (2026-12-05)

**Decision.** An `lxml` parser that produces text blocks, structured tables and inline XBRL
facts in one pass, with Item segmentation for 10-K, 10-Q and 8-K.
**Alternatives.** `edgartools` item extraction.
**Why.** Tie-outs need what generic extractors drop: which XBRL fact sits in which table cell,
the table's scale, signs from `sign="-"`. The parser is checked on synthetic documents that
reproduce each known quirk; `edgartools` will be a dev-time cross-check of Item boundaries on
real filings, not a dependency.

## 010. Fixtures recorded from real SEC responses (2026-12-05)

**Decision.** `scripts/build_fixtures.py` runs the integration scenarios against SEC, records
every response (404s included) and commits trimmed copies in the cache's own layout. Tests read
them with `offline=True`.
**Alternatives.** Hand-written JSON; VCR-style cassettes.
**Why.** Real responses catch shape surprises that hand-written ones never will, and using the
cache layout means the production code path runs unchanged. SEC data is public domain, so it
can be committed. JSON trimming rewrites numbers byte for byte (tested).

## 011. Tooling: mypy strict, ruff, pytest with deselected live tests (2026-12-05)

**Decision.** `mypy --strict` with the Pydantic plugin is the type gate. Live SEC tests carry
`@pytest.mark.live` and are deselected by default. CI pins GitHub Actions to commit SHAs.
**Alternatives.** pyright; Astral's `ty`.
**Why.** mypy strict is the most established gate for a typed Python codebase today. `ty`
reached 1.0 days before this project started; worth revisiting once it has a track record.
Pinning actions to SHAs means a moved or compromised tag cannot change what CI runs.

## 012. No LiteLLM (2026-12-05)

**Decision.** Model access goes through `pydantic-ai` (Phase 3), not LiteLLM.
**Why.** LiteLLM had two PyPI supply-chain compromises in 2026 (March and October). A
provider-agnostic loop is available without it.

## 013. Claude through the Max plan's API credits (closed 2026-12-07: option A)

**Context.** Diego's constraint: use his Claude Max subscription, no paid API providers.
**Decision.** Option A: the Max plan's included monthly API credits, claimed in a Console
organization. Authentication is the `ant auth login` profile (OAuth, inference scope): no API
key in `.env` or anywhere else; `AsyncAnthropic()` with no arguments picks the profile up. An
`ANTHROPIC_API_KEY` in the environment or `.env` still works, for anyone running TieOut with
their own key. Haiku 5.5 is the default model; Sonnet or Opus runs and full ablations are
sized and approved before they run.
**Alternatives.** Option B: the Claude Agent SDK on the subscription login, locked down (no
built-in tools, strict MCP config, no settings or memory).
**Why.** One agent loop (`pydantic-ai`) for every model, so the ablations compare models and
not harnesses; real token counts and list-price costs; and the interactive Claude Code limits
stay untouched. Option B is allowed for individual use, but thousands of eval runs are a grey
area, and Claude would run in a different loop than the open model, a confound.

## 014. Demo on Cloudflare (2026-12-05)

**Decision.** Static front end on Cloudflare Workers static assets; a live backend only if
needed and approved.
**Why.** Diego's choice; Hugging Face Spaces now requires a paid plan for this kind of app.

## 015. Older filing-list pages fetched on demand (2026-12-06)

**Decision.** `submissions()` reads the main file only (header, `recent` filings and the list
of older pages). Searches read older pages newest first until `limit` filings match and skip
pages filed before the requested year; filing lookups try the pages around the accession's
year first. `search_filings` reports `has_more` instead of a total.
**Alternatives.** Load every page up front (the Phase 1 draft).
**Why.** JPMorgan files thousands of structured-note documents a year: its list has 72 older
pages, and every search downloaded all of them (9 s at 8 req/s, before any real work). A
total match count would need the same downloads; `has_more` is what the agent can act on.

## 016. Financial-statement filings beat other XBRL sources (2026-12-06)

**Decision.** For a period, `get_xbrl_fact` considers values from 10-K / 10-Q (and 10-KT,
10-QT, 20-F, 40-F, amendments) first; values from other forms count only when no periodic
report has one. `get_frame` results carry a hint to confirm figures with `get_xbrl_fact`.
**Why.** Since 2025, proxy statements (DEF 14A) tag a pay-versus-performance table that repeats
net income, often rounded, and they are filed after the 10-K, so "latest" picked them:
JPMorgan FY2024 came out as 58,500,000,000 instead of 58,471,000,000. Only real data showed
this. SEC's frames API makes the same choice and cannot be steered.

## 017. Successor registrants: a hint, not a silent switch (2026-12-06)

**Decision.** Tools accept any CIK, listed or not. A curated list maps successor registrants to
their predecessors (each with the successor's 8-K12B as source); misses on a successor name
the predecessor's CIK. No lookup moves to another CIK on its own.
**Alternatives.** Fall back to the predecessor automatically.
**Why.** Since 2026-07-01 the XOM ticker belongs to ExxonMobil Holdings Corp (new CIK, XBRL
from 2025), while Exxon Mobil Corp's history stays under CIK 34088, which has no ticker. A
silent fallback would cite one registrant's filing under another's name; a hint keeps every
value attributed to the company that filed it and costs the agent one more call.

## 018. Parser checked against SEC's own extraction (2026-12-06)

**Decision.** An integration test pairs every non-dimensional inline XBRL value the parser
reads from real filings with SEC's companyfacts value for the same filing and period, and
requires agreement at the precision the filing declares (`decimals`). Item boundaries are
compared with edgartools by Dice overlap of word multisets.
**Why.** The two paths are independent: our scale / sign / format handling against SEC's
extraction of the same facts. The precision rule is the one tie-outs will use: a value tagged
"$10.7 billion" with `decimals="-8"` agrees with 10,727,000,000 and nothing looser is
accepted. The edgartools comparison is a reference, not ground truth: where they differ, the
report lists the Items so each difference can be judged.

## 019. Own calculator: an `ast` whitelist over `Decimal` (2026-12-07)

**Decision.** `calculate` parses the expression with `ast` in eval mode and evaluates only
numbers, named variables, `+ - * / **`, unary minus and eight named functions, in `Decimal`
with 34 significant digits. Literals are read from the source text. Length, node count, depth,
exponent and magnitude are capped. Every operation is returned as a step.
**Alternatives.** `eval` with restricted globals; `simpleeval`; `sympy` or `numexpr`.
**Why.** `eval` cannot be made safe. `simpleeval` computes in floats and has had sandbox
escapes. `sympy` and `numexpr` are large dependencies for four operators and bring floats or
symbolic semantics we don't want. About 160 statements can be read and tested completely: attack
strings in the tests, and a property test against exact fractions with a rounding bound
propagated per operation (a bound relative to the result fails on cancellation).

## 020. Rounding-consistent matching, no percentage tolerance (2026-12-07)

**Decision.** A stated figure agrees with a reported value when they differ by at most half a
unit of the figure's last digit shown ("$391.0 billion": within $50 million; "$391 billion":
within $500 million). The boundary is inclusive. Text evidence must be printed at least as
precisely as the claim.
**Alternatives.** A fixed relative tolerance (0.5%, 1%).
**Why.** The figure's own precision is the only tolerance its writer asserted. A 1% tolerance
would verify "$394.9 billion" for revenue of $391.0 billion, exactly the kind of error the
verifier exists to catch. The adversarial set measures what this rule lets through: no altered
figure verifies.

## 021. An XBRL disagreement is final (2026-12-07)

**Decision.** Status precedence is `verified_xbrl` > `found_in_text` > `unverifiable`. When a
claim names a concept and period and XBRL has a value that disagrees, the verdict is
`unverifiable` with the reason (contradicted, scale, sign, period, unit), whatever the filing
text says. Text is checked only when XBRL has no value for the claim. Derived figures are
recomputed from the reported inputs, not the rounded ones stated, and take the weakest status
of their inputs.
**Alternatives.** Accept the text whenever the figure is printed in the cited filing.
**Why.** Filings print many years side by side, so a wrong-year figure is almost always printed
somewhere in the 10-K it cites. Letting text override XBRL would launder exactly those errors
into `found_in_text` (the adversarial set checks that it never happens). Recomputing from
reported values keeps a rounded input from hiding a wrong calculation.

## 022. Table units from context; unknown-scale money backs nothing large (2026-12-07)

**Decision.** A table's scale comes from its caption, its header rows, or the end of the text up
to four blocks before it ("... as follows (in millions):"), or it is inherited from the table
right before it. A unit-less paragraph longer than a heading ends a run of tables. Rows about
per-share amounts and percentages are read unscaled. A table that still has no units but prints
dollar amounts of 1,000 or more backs no figure of 1,000 or more.
**Alternatives.** Captions only; or read every unscaled table as printed.
**Why.** Notes state units once above several tables, so captions alone left 21 of 53 tables
in Apple's 10-K unscaled, and "$5,287" (million) would have backed a claim of $5,287. The
remaining unknowns are rare (1 of 288 tables in five filings) but are the same risk, so for
money the verifier gives up recall rather than accept a figure with the scale dropped.

## 023. Fiscal periods named by dates, anchored on the latest 10-K (2026-12-07)

**Decision.** Fiscal years are counted in whole years back from the end date of the latest
10-K, whose own `fy` names them. A quarter is placed by how many quarters before its fiscal year
end it ends, counted from the 10-K that reports that year when there is one. A period that ends
after its filing date (an outlook) is ignored. Before a company's first 10-K, the latest 10-Q's
projected year end is the anchor.
**Alternatives.** Trust each filing's `fy`/`fp` (decision 006 as first written); normalize by
the calendar year of the period end.
**Why.** Filings' own labels drift: Walmart's filings before 2015 say `fy=2013` for the year
Walmart calls fiscal 2014, NVIDIA's did the same in 2011-2014, NVIDIA's 10-Q for the quarter
that ended 2010-05-02 says Q2 (it is Q1), and Target's 10-Q for Q3 2022 says `fy=2023`. With
those labels, "Walmart FY2013" returned fiscal 2014's revenue. The calendar year of the end
date is no fix either: Johnson & Johnson's fiscal 2022 ended on 2023-01-01. Counting from the
latest 10-K uses the naming a user asks in, and day counts absorb 52/53-week calendars.

## 024. The MCP server on the official SDK; misses are answers (2026-12-07)

**Decision.** `tieout-mcp` is built on the official MCP Python SDK (`mcp` 2.3, `MCPServer`,
stdio), with one SEC client per server created in the lifespan. Every tool returns a Pydantic
model and describes every parameter. "SEC has no such value" is a normal result with hints
(`found=false`, or `unverifiable`); a request the caller must fix (unknown ticker or Item,
malformed period or expression) is a tool error whose text ends with the hints.
**Alternatives.** Standalone FastMCP 4.x; returning every miss as an error.
**Why.** The official SDK covers a plain tool server and is the reference implementation
clients are tested against; FastMCP's extras (proxies, composition) aren't needed here. One
client per server means one rate limiter and one cache for every call. Separating "no value"
from "bad request" matters to a model: the first is something to report or abstain on, the
second something to retry.

## 025. An adversarial set as a regression test (2026-12-07)

**Decision.** `tieout.evals.adversarial` builds true and altered figures from values the
companies reported (+/-1%, one tick, x1,000, sign, wrong year, another company, Spanish
"billones", and the same with a cited 10-K instead of a concept). An integration test asserts
the run on the recorded fixtures: every true figure verifies, no altered one does, and each
error gets its own reason. `scripts/adversarial_report.py` writes the numbers to
`docs/evidence/`.
**Why.** The claim "verified" is only worth its false-verification rate, so that rate is
measured on every test run rather than once. Alterations that still agree with a reported value
at the precision shown are dropped, so the set never asks the verifier to reject a figure that
is right. The text cases are built from values the cited 10-K reports in its own XBRL, so a
"true" text case is one the filing really prints.

## 026. FinanceBench documents mapped to EDGAR filings by fiscal year (2026-12-07)

**Decision.** Each FinanceBench 10-K and 10-Q (`doc_name` such as `3M_2022_10K`) is mapped to
one EDGAR accession in `evals/data/financebench_filings.csv`, committed (our own data, no
FinanceBench text). A 10-K is the one whose period of report falls in the named fiscal year,
taking the year as that of the period end minus ten days, so a 52/53-week year that ends on
January 1 belongs to the year before. A 10-Q is the one that SEC's companyfacts list with the
named fiscal year and quarter (the filing's own `fy` and `fp`, from its cover facts). The
dataset itself is downloaded at a pinned revision into the cache.
**Alternatives.** The filing date's year; the EDGAR full-text search on the document's title;
FinanceBench's own source links.
**Why.** Filing years are off by one for every December year end; the links point to company
websites and PDFs for most documents (9 of 72 carry an accession number, and all 9 agree with
the mapping). Johnson & Johnson's fiscal 2022 ended 2023-01-01 and its fiscal 2021 on
2022-01-02: the period-end year alone mapped "2022" to the fiscal 2021 10-K.

## 027. Evidence aligned to chunks by character 10-grams, thresholds set first (2026-12-07)

**Decision.** A FinanceBench evidence passage's gold chunks are the EDGAR chunks covering at
least 60% of its character 10-grams, after both are lower-cased and stripped to letters and
digits; a passage split across two or three consecutive chunks aligns to the run; other chunks
within 90% of the best coverage are gold too. Unaligned passages are listed and left out of
recall. The thresholds were set by reading alignments before any retriever ran.
**Alternatives.** Token overlap; page numbers; asking a model to judge relevance.
**Why.** The evidence is text extracted from PDFs, which glues words ("Cashandcashequivalents")
and splits tables differently from the HTML TieOut indexes: token overlap failed on exactly the
table passages that matter most. Squashed character n-grams are blind to those differences.
Alignment that depends on no retriever cannot favor one; a model judge would add cost and its
own errors.

## 028. Absolutely positioned layouts read as lines (2026-12-07)

**Decision.** Sibling divs positioned absolutely at the same `top` are one printed line, and
the parser joins them into one block.
**Why.** General Mills' fiscal 2022 10-K (one of FinanceBench's documents) prints its tables as
one positioned div per cell. Read one block per div, a figure repeated down a column looked
like a page artifact and was removed, and statement rows lost their numbers. Such layouts still
yield no structured tables, so units there come from the text only (STATE, limitations).

## 029. The agent calls the tools in-process; tie_out is not one of its tools (2026-12-07)

**Decision.** The agent gets `search_filings`, `search_filing`, `get_section`,
`get_xbrl_fact`, `get_frame` and `calculate` as `pydantic-ai` tools that call the same
functions the MCP server wraps, with the same descriptions and argument types
(`tieout.tool_args`). Checking figures is the orchestrator's step, after the model answers.
A request the model can fix comes back as a failed tool result with the hints (`ToolFailed`),
not as a retry that uses up a budget.
**Alternatives.** The plan's MCP toolset over the in-process server; giving the model
`tie_out`.
**Why.** In-process calls keep exact types and per-tool timing for the traces and skip a
serialization hop; the MCP server is tested on its own, over stdio as Claude Code runs it.
With `tie_out` in the model's hands, the no-verifier ablation would still verify whenever the
model chose to, and the measured effect of verification would shrink for the wrong reason.

## 030. Figures as placeholders, declared apart (2026-12-07)

**Decision.** The model answers by calling `submit_answer` with prose in which every amount,
percentage, ratio and per-share value is a placeholder (`{f1}`), and a list of figures, each
with its source: an XBRL concept and period, a filing (and Item), or a calculation whose
inputs are figures with sources. Digits left in the prose are found by a deterministic
pattern and reported as undeclared.
**Alternatives.** Free text, with figures extracted afterwards by a parser or a second model;
provider-specific structured output.
**Why.** Extraction from free text either misses figures or invents sources for them; a
declared figure carries the claim the verifier needs. An output tool works the same on every
backend, local models included.

## 031. One repair round, then abstain on an unbacked key figure (2026-12-07)

**Decision.** The verifier's report (each unbacked figure with its reason, evidence and hints;
undeclared digits; a reply in the wrong language) goes back once, in the same conversation.
After it, TieOut abstains if any figure that answers the question (`key`, or every figure when
none is marked) is not `verified_xbrl` or `found_in_text`, if a placeholder has no declared
figure, or if the answer states amounts only as undeclared digits. Other unbacked figures stay
in the answer, marked unverifiable.
**Alternatives.** No repair; repeated rounds until clean; abstaining on any unbacked figure.
**Why.** One round fixes the common slips (a scale word, a rounded input) at a bounded cost;
more rounds mostly pay for a model arguing with the evidence. Abstaining on side figures would
throw away right answers for a footnote; presenting an unbacked answer figure is the failure
TieOut exists to prevent.

## 032. Figures declared in English number format, written in Spanish by code (2026-12-07)

**Decision.** The model declares every figure in English number format, whatever the answer's
language ("$101,832 million", "15.5%"), and the verifier reads it as English. A Spanish
answer's figures are rewritten by `agent.localize` ("101.832 millones de dolares", "15,5 %"),
and a rewrite is kept only if parsing it as Spanish gives back the same value, precision and
unit.
**Alternatives.** Asking the model to write Spanish number format (the first version).
**Why.** In a live run Haiku 5.5 wrote "88.136 mil millones" (1,000 times too large) and, after
the repair round, "101,832 millones" with English separators; TieOut abstained on figures that
were right. And "101,832 millones" is ambiguous in Spanish itself: 101.832 million in Spain,
101,832 million in Mexico. Formatting is deterministic work, so code does it.

## 033. Bounded, priced, traced runs (2026-12-07)

**Decision.** Every run has a request limit (25 model responses, both rounds together), a
per-request input limit of 100,000 tokens, and for priced models a cost limit per question
(`TIEOUT_MAX_USD_PER_QUESTION`, default $0.10). Costs are list prices from `genai-prices` (the
table `pydantic-ai` ships) applied to each response's token counts, cache reads and writes
included; local and replayed runs cost $0. Anthropic prompt caching is on: a breakpoint after
the system prompt (tools and instructions, shared by every question) and the automatic one
that follows the conversation. Each run writes a JSONL trace (one line per model call, tool
call and check, with tokens, cost and latency) and its messages, which `replay:` re-runs
without a model.
**Alternatives.** A hand-kept price table (the plan's `pricing.yaml`); no per-question cap.
**Why.** A runaway loop must not be able to spend the month's credits; one table maintained
upstream beats a copy that goes stale. Replayable traces let CI exercise the whole loop on
recorded answers for free.


## 034. Local retrieval models in float16, GPU memory released per filing (2026-12-07)

**Decision.** On a GPU (CUDA or Apple MPS) the embedding model and the reranker are loaded in
float16, and the allocator's cache is emptied after each filing is embedded and after each
query is reranked; on CPU they stay float32. The reranker reads at most 2,048 tokens per pair
(chunks are at most ~4,000 characters).
**Alternatives.** float32 everywhere; bfloat16; a cap on the MPS allocator
(`PYTORCH_MPS_HIGH_WATERMARK_RATIO`).
**Why.** The first full recall run, float32 with nothing released, grew to 21 GB on a 24 GB
machine, filled the swap and embedded 3 of 72 filings in about half an hour before it was
stopped. Measured on 296 chunks of one FinanceBench 10-K (M5 Pro): float16 23.6 chunks/s and
3.4 GB held by the MPS driver, float32 10.4 chunks/s and 5.0 GB; the two sets of vectors agree
at cosine >= 0.9998 and give the same top-10 neighbours for 20 sample queries. The reranker in
float16 scored a matching passage 0.9987 and two unrelated ones below 0.0003. A watermark cap
turns swapping into an out-of-memory error without making the run fit.

## 035. `search_filing` reranks by default; `dense` is the fast option (2026-12-07)

**Decision.** `TIEOUT_RETRIEVAL_MODE` defaults to `rerank`: BM25 and dense rankings fused by
reciprocal rank, and the top 30 re-scored by Qwen3-Reranker-0.6B. `dense` is the documented
choice when latency matters more; without the retrieval extra, search falls back to BM25.
**Alternatives.** `hybrid` (the plan's default before measuring), `dense`, a deeper rerank
pool, reranking the dense ranking instead of the fused one.
**Why.** Evidence recall on the 164 FinanceBench 10-K and 10-Q evidence passages
([report](evidence/retrieval-recall.md)): recall@5 / @10 is 61.6% / 75.0% for `rerank`, 50.0% /
64.6% for `dense`, 43.9% / 54.3% for `hybrid` and 22.6% / 26.8% for `bm25`. Fusion did worse
than dense alone because BM25 is weak on these questions: they use an analyst's words
("revenue", "statement of income", "quick ratio") where filings print "total net sales" and
"statements of operations", and carry long answer-format instructions. The reranker places 96%
of the passages its pool holds in the top 10 (of its 41 misses at 10, 36 are outside the fused
top 30), so the pool, not the reranker, is the limit; dense and fused pools of 30 hold about
the same share (79.3% and 78.0%), so the pool source was left as is. The cost is time, not
money: 6.8 s per query on an M5 Pro against 59 ms for `dense`, plus embedding a filing once
(31,844 chunks of 72 filings in 2,152 s, 30 s per filing on average). A model call in the agent
loop takes seconds too, and a passage found in the first search saves calls that cost tokens;
Phase 4 measures the end-to-end effect.

## 036. A derivation's inputs are a named list (2026-12-07)

**Decision.** `Derivation.inputs` is a list of figures, each with a `name` (its variable in the
expression), instead of a mapping from names to figures. A mapping is still accepted and
converted on validation, so earlier `tie_out` callers keep working.
**Alternatives.** Keep the mapping; let each backend repair the shape.
**Why.** The first `tieout ask` run on `qwen3.5:9b` (Ollama) found both revenue figures and
computed the growth with `calculate`, then sent the inputs as a list three times against a
schema that asked for an object with free-form keys, and the run stopped at the output retry
limit. Objects with arbitrary keys (`additionalProperties`) are the JSON Schema shape models
and providers handle worst, and OpenAI's strict mode cannot express them at all; a list of
objects with fixed fields works everywhere. On the next run the model wrote the list
correctly. Claude Haiku 5.5 gave the same answer as before the change.

## 037. TieOut-XBRL: gold from companyfacts by rules of its own, split by company (2026-12-07)

**Decision.** 40 companies across nine sectors, eight questions each (lookup, growth, margin,
balance-sheet ratio, three-year revenue CAGR, change, a cross-company revenue ratio, and one
to decline: a gross profit the company does not report, or a fiscal year that has not ended),
each written in English and Spanish: 320 questions, 640 items. Every question states the
fiscal year's end date and the precision wanted. Gold values come from SEC companyfacts with
rules independent of `get_xbrl_fact`: a fiscal year is a 10-K's current period, named by
counting back from the latest 10-K (whose name is the majority of each 10-K's declared focus
plus its rank); a value is used only when every us-gaap tag of the metric's alias list that
reports it agrees, and when no 10-K or 10-Q ever reported another value for any of those
tags and the period; arithmetic in `Fraction`. Companies, not questions, are split: 15 dev,
25 test (seed 2026). The test file's SHA-256 is committed next to it.
**Alternatives.** Gold from `get_xbrl_fact` (one bug would grade itself right); hand-written
questions (few, slow, not reproducible); splitting questions at random (a model tuned on one
company's dev questions would meet the same company in test); dropping Spanish.
**Why.** An exact, independent gold is what makes "accuracy" mean something, and a value the
company reported two ways is left out rather than guessed. The first smoke run found the one
leak these rules had: a proxy statement's pay-versus-performance table tags Verizon's
consolidated net income as `NetIncomeLoss`, which looked like a restatement, removed that tag
and left `ProfitLoss` (a different net income) alone as gold. Proxy statements no longer
count and a restated year is never filled in from another tag; the set was rebuilt before any
test run (4 dev and 3 test questions changed, [evidence](evidence/eval-smoke.md)). Rebuilding
the set (`scripts/build_xbrl_set.py`) changes the test file only if SEC's data changed, and a
changed file is refused for final runs until it is locked again and recorded in STATE.

## 038. Answers graded by code at the precision the question asks (2026-12-07)

**Decision.** The value of an answer is its key figure (else a declared figure, else a number
in its prose), read with `parse_quantity`. It is right when it is within half a unit of the
precision asked ($0.5 million, 0.05 points, 0.005) of the exact gold, in the gold's unit
(dollars accepted for per-share questions). A decrease written as a positive figure counts as
negative when the prose says "fell", "declined", "cayeron" and the like. Within 1% is reported
apart. A run that stopped is an error, not a wrong answer.
**Alternatives.** A model judge for every answer; a fixed 1% tolerance; exact string match.
**Why.** Deterministic grading costs nothing and cannot drift; a tolerance looser than the
precision asked would count the rounding errors tie-out is built to catch.

## 039. Fabricated figures: an oracle independent of the verifier (2026-12-07)

**Decision.** A figure is fabricated when it matches, at its stated precision, no value the
question's companies ever reported in XBRL (any concept, period, unit), nor the gold, its
inputs, or a difference, ratio or percentage change between two of those inputs or between two
amounts the answer states or cites that are themselves reported values. TieOut-XBRL only.
Citation precision (declared figures their own citation backs) comes from `tie_out`; with the
verifier off it is measured by tying out the final draft after the run, which changes nothing
in the answer.
**Alternatives.** Count unverifiable figures as fabricated (the verifier would grade itself);
a model judge of fabrication; the oracle on FinanceBench too.
**Why.** The thesis is that verification lowers fabricated figures, so the measure must not
come from the verifier. The oracle is lenient (any reported value grounds a figure), so the
rate is a lower bound. A rate computed right from the wrong year's reported values is wrong
but not fabricated (the first version called it fabricated; found in the smoke run). On
FinanceBench, answers compute figures from inputs no gold lists, so the same test would
overcount.

## 040. FinanceBench: the question as asked, all held out, judge where code cannot grade (2026-12-07)

**Decision.** The 127 questions about a 10-K or 10-Q found on EDGAR, less two known errata
(`evals/data/financebench_exclusions.csv`: issue 7's wrong Best Buy answer, issue 5's
undated forecast), are asked as written: the agent finds the filing itself. FinanceBench has
no dev split: every run of it is a final run. A reference that is one number with a unit cue
is graded by code (within 1% or half its last digit); the rest by Claude Haiku 5.5 with a
fixed rubric, which sees only the question, the reference and the candidate. The judge is to be
validated against 40 answers labeled by hand before its numbers are reported.
**Alternatives.** Give the agent the document (FinanceBench's "oracle" setting); a dev subset
of FinanceBench; a stronger judge; grading everything by judge.
**Why.** A user asks without naming an accession number, and Vals AI's finance benchmark gives
agents the question alone. Phase 3 already used FinanceBench's evidence to choose the
retrieval mode (decision 035); tuning anything else on it would make its number meaningless.

## 041. Intervals by cluster bootstrap over companies (2026-12-07)

**Decision.** Every metric is a ratio of sums with a 95% percentile interval from 10,000
resamples of companies (seed 2026); paired differences between configurations reuse the same
draws. At 0% or 100%, where resampling has no spread, the open side is the rule of three over
the items (or figures) counted: below 3/n.
**Alternatives.** Resampling questions; BCa intervals; Wilson intervals per metric; the rule
of three over companies.
**Why.** Questions about one company fail together (a fiscal calendar misread, an odd tag), so
resampling questions overstates certainty: on synthetic data with ten all-right and ten
all-wrong companies, the clustered interval is more than twice as wide. The first smoke report
showed "100.0% [100.0, 100.0]" for ten items, which says nothing. The rule of three over
companies was tried first and dropped: on the dev baseline's 210 answerable items (15
companies), 208 right got [97.1, 100.0] from the bootstrap, while 210 right would have got
[80.0, 100.0]: two more successes would have widened it. With no failure at all there is no
clustering of failures to correct for, so counting items is the bound.

## 042. Eval runs: resumable, capped before they spend, held-out gate (2026-12-07)

**Decision.** A run appends each graded result as it finishes and resumes from the file. A
question starts only while the money spent plus every running question's own cap fits the
run's cap (otherwise it waits, and the run stops when nothing is left running); each
question stops at its own cap. Rate limits, overloads, server errors and dropped connections
(pydantic-ai's error classes) are retried three times with backoff; quota and authentication
errors and budget stops are not. A test split needs `--final` and an intact lock, and every
final run is appended to `evals/final-runs.jsonl`. `--limit` takes a seeded sample.
**Alternatives.** Checking the cap after each answer (a run can overshoot by its concurrency
times the per-question cap); a fixed list of items for smoke runs; no gate, a convention.
**Why.** Diego's credits are the budget, so a run must not be able to spend past its cap
whatever happens; a crash or a rate limit must not cost a rerun; and a test number is only
honest if the test set was run once per configuration, which the log makes checkable.

## 043. A final run is reported as run; defects it reveals in the set are listed apart (2026-12-07)

**Decision.** The baseline's test number is the one the locked set gave: 96.5% accuracy. Its
14 wrong answers trace to seven questions whose gold measures another quantity than the
question asks (`docs/evidence/eval-baseline.md`); they are listed with the evidence, and the
statement that the model answered all 400 right against the filings is made next to the
official number, never in its place. Nothing was changed before the run was reported; Diego
then chose to fix the rules and rebuild the set (decision 044), so 96.5% stays the number of
version 1 of the test split.
**Alternatives.** Report the number without the defective items; fix the generator, rebuild
and rerun quietly; drop the run.
**Why.** A held-out number is credible because nothing was adjusted after seeing it. A
corrected number computed after the fact is a different, weaker claim, so it is labeled as
such, and the defects stay visible to anyone checking the set.

## 044. A metric's tags name one quantity; agreement over every periodic report; set rebuilt (2026-12-07)

**Decision.** The alias map of `get_xbrl_fact` and of the generator lists, for each metric,
only tags of the same quantity: `cash` is `CashAndCashEquivalentsAtCarryingValue` alone, and
the total with restricted cash is its own metric (`cash_and_restricted_cash`); `us-gaap:Cash`
(cash alone) is no alias. `revenue` adds `RegulatedAndUnregulatedOperatingRevenue`, the total
operating revenues of utilities, ahead of contract revenue. The generator now checks what its
docstring and decision 037 already said: a year is dropped when any tag of the metric reported
another value for the period in any 10-K or 10-Q, a prior-year column of a later report
included. TieOut-XBRL was rebuilt from the same cached SEC data (version 2): 2 dev questions
and 13 test questions changed (each in both languages). `tieout eval report --against`
refuses runs on different versions of a set, since ids are reused.
**Alternatives.** List the seven defective questions as errata and keep the set (no rerun,
comparable with the baseline, but a generator known to be wrong); keep the aliases and pick
the first tag (the ambiguity stays hidden).
**Why.** The Sonnet baseline's 14 wrong test answers (decision 043) were all gold that named
another quantity than the question. A Phase 5 matrix will spend most of its budget on this
set, so it should be right; the baseline's configuration reruns on version 2 as part of that
matrix. The same aliases fed the agent's own tool, which returned Chevron's restricted-cash
total when asked for cash.

## 045. Table units from header cells and whole-document statements; Item 8 by its auditor's report (2026-12-07)

**Decision.** The filing parser takes a table's units from its caption, then from each cell of
its first three rows ("(millions, except footnotes)", "Millions of dollars"), then from the
text just before the table, and last from units the document declares once for all of its
tables: a short units line, or a sentence such as "All amounts are presented in millions of
dollars, unless otherwise specified", which holds until the next declaration. When Item 8
only points to statements printed under a later Item heading, they join Item 8 from the
auditor's report heading that follows Item 8 to the end of the section that contains it.
**Alternatives.** Units from captions and the preceding text only (misses the cases above);
infer the scale from the size of the numbers (guesses where the filing states it).
**Why.** Of the 18 test figures tie-out did not back in the version 1 baseline, 9 were correct
figures in tables whose units the parser missed or in statements it did not place under
Item 8. With the verifier on, they would have turned right answers into abstentions.
**Where these fixes came from.** The failure classes behind this decision and decisions 046
and 047 were found by reviewing the version 1 test run (decision 043), and the parser was
checked on the filings where they appeared, which belong to test-split companies (Chevron,
Deere, Target). The fixes are general rules tested on synthetic documents, and the agent was
only run on dev, but the Phase 5 test numbers are not blind to these failure classes. So,
decided before any Phase 5 test run: the matrix report gives every configuration's results
without those three companies next to the full ones, and the full dev runs (decision 050)
measure the changes on companies that review never looked at.

## 046. Tie-out names rescaled and reversed derivations; derivations work in full units (2026-12-07)

**Decision.** When a derivation does not reproduce its figure, tie-out also tries the
recomputed value times 10^3, 10^6 or 10^9 and with the opposite sign; if one of those agrees,
the hint says the expression rescales the amount or gives the opposite sign, so the repair
round can fix it. The tool guidance says that TieOut recomputes in full units (no
"/ 1000000" in an expression), that a reported value keeps its sign, that a change described
in words may be a positive amount if its derivation computes earlier - later, and that no
unit follows a figure's placeholder. Matching is unchanged: a hint explains a failure and
never passes a figure (decisions 020-021).
**Alternatives.** Accept a derivation that agrees after rescaling (a looser rule, and one more
way for a wrong figure to pass); leave the model to abstain.
**Why.** In the version 1 test baseline, six correct answers rescaled inside their derivation
and two stated a decrease against later - earlier. Both fail tie-out for a reason the model
can fix once it is named.

## 047. The fabricated-figure oracle also reads the filings an answer cites (2026-12-07)

**Decision.** A figure that no companyfacts value grounds is looked up in the filings the
answer cites (its figures' sources and their derivations' inputs), restricted to the item's
companies. Every number printed there, read by the oracle's own tag-stripping reader at
scales 1, 10^3, 10^6 and 10^9, grounds the figure if it agrees at the figure's precision or a
finer one. Cited filings are only fetched for figures XBRL leaves ungrounded.
**Alternatives.** Reuse TieOut's filing parser (a parser bug would then hide in the system and
in its grader at once); keep companyfacts only.
**Why.** The version 1 baseline counted six correct figures printed only in Chevron's 10-K as
fabricated, the known limitation of decision 039. A grader that shares code with what it grades
cannot see that code's mistakes, so the reader uses no part of the verifier, calculator or
parser.

## 048. Replay by folder; an eval smoke on every PR (2026-12-07)

**Decision.** `replay:<folder>` answers each question with the run saved for it, found by its
first prompt and the number of model responses so far: stateless, so questions replay
concurrently and a repair round gets the responses that followed. CI replays ten recorded dev
answers of Haiku 5.5 with the verifier on (`tests/fixtures/eval-smoke/`: the traces, the
3.2 MB of SEC responses they need and their grades) through `tieout eval run` with SEC
offline, and fails if any grade differs.
**Alternatives.** Call a model in CI (spends credits, and its answers change from run to run);
unit tests only (a change in parsing, tie-out or grading that alters a real answer's grade
would pass).
**Why.** Everything that moves an eval number apart from the model (parser, tie-out, oracle,
grading) runs end to end on real filings on every PR, at no cost. Reading cited filings only
for ungrounded figures (decision 047) halved the fixture, from 6.1 MB.

## 049. The ablation matrix: paired effects, a Pareto frontier, one plot in two themes (2026-12-07)

**Decision.** `tieout eval matrix` takes runs over the same items of one version of a set (it
refuses others) and reports, per configuration, accuracy, false abstention, fabricated
figures, answers fabricating, citation precision, cost per question and median latency, with
95% cluster-bootstrap intervals; per model, the paired difference of removing the verifier
and of removing the calculator; and the Pareto frontier, where a run is on the frontier if it
is more accurate than every cheaper run. The plot puts cost per question on a symmetric log
axis, linear below $0.0001 so that $0 local runs appear; color says which configuration and
marker shape repeats it, each model is named once above its runs, the frontier is a staircase
and the intervals are bars. It is written in light and dark themes, as SVG with real text and
as PNG.
**Alternatives.** One plot per model; color by model (the configuration, which is the point,
would need a second cue anyway); a linear cost axis (everything below Sonnet piles up at zero).
**Why.** The thesis is a paired claim, the same questions with and without the verifier, so
the effect is a paired difference with its own interval, not two intervals that overlap. The
x position already says which model a point is; color is left for what was ablated.

## 050. Matrix budget: Haiku and Sonnet in three configurations, no Opus, dev first (2026-12-07)

**Decision.** Approved by Diego on 2026-12-07, with $8.29 of the month's $100 of credits
spent: Haiku 5.5 and Sonnet 5.5, each full, without the verifier and without the calculator,
on TieOut-XBRL test version 2 (estimated $1.5 and $16.4), each after a full dev run in the
full configuration (estimated $0.25 and $3) that checks the Phase 5 changes before test.
Sonnet without the verifier runs again because its Phase 4 run is on version 1 and older
code (decision 044). Opus 5.5 full (estimated $11.6) is left out. qwen3.5:9b runs locally at
$0; its share is sized from a 10-question dev run.
**Alternatives.** The full plan with Opus (about $33); Haiku only (about $2, with no Sonnet run
on the current code).
**Why.** The verifier's effect is measured by the Haiku and Sonnet pairs; Opus would add one
point on the frontier for more than half the matrix's cost.

## 051. Eval runs read pinned SEC data (2026-12-24)

**Decision.** Every Phase 5 run sets `TIEOUT_SEC_PINNED=true`: a cached SEC response never
expires and only what is missing is downloaded. A run's configuration records it.
**Alternatives.** The normal cache (API responses expire after a day); offline mode (a filing
no earlier run opened would fail as a tool error and count against the model).
**Why.** The set's gold was computed from the responses of 2026-12-07 and the runs started on
2026-12-24. With the normal cache each run would download companyfacts again, so two
configurations could differ because SEC's data did. The pin is on the cache, not on time: a
filing opened for the first time is downloaded that day, and is immutable once accepted.

## 052. FinanceBench: Haiku in three configurations, code-graded questions reported first (2026-12-24)

**Decision.** Fixed before any FinanceBench run. Haiku 5.5 runs full, without the verifier and
without the calculator on the 125 questions. What is reported now is the
`metrics-generated` kind: 50 questions whose reference is one number, all graded by code. The
other 75 are graded by the judge except two; their accuracy is withheld until the judge is
validated on 40 answers labeled by Diego (decision 040), with
`scripts/judge_labels.py`. Sonnet is left out.
**Alternatives.** Report the judge's grades with a warning; label the 40 answers with another
model; add Sonnet (estimated $6.5 per configuration).
**Why.** Labels from a second Claude model would measure whether two Claude models agree, not
whether the judge is right. Without the judged part, a Sonnet pair would cost about $13 for
50 questions, too few to resolve the small effect expected on a model that already declares
its figures well.

## 053. Fabrication is counted on what the reader sees, in either number format (2026-12-24)

**Decision.** Found in the Haiku dev run and fixed before any Phase 5 test run. (1) An answer
the verifier turned into an abstention counts no figures: its draft is never shown. (2) A
number typed into the prose of a Spanish answer is read in Spanish and in English format, and
is fabricated only if neither reading is grounded.
**Alternatives.** Count the held-back draft's figures (what the model would have said, which
the run without the verifier already measures); read by the answer's language only.
**Why.** Both errors bent the comparison this project is about. The first charged the verifier
with figures it had stopped (10 of the 590 in that run, all in two malformed drafts). The
second read "$77,267 million" in a Spanish answer as 77.267 million and called it fabricated,
which would have inflated the rate without the verifier, where such drafts are shown. No grade of
right or wrong changes.

## 054. Untraced answers: a metric added after the runs (2026-12-24)

**Decision.** The reports now carry the share of answers that show at least one number tie-out
does not trace to a source: a declared figure that is unverifiable, or digits typed into the
prose. Declining shows no number, so it counts as zero. In a matrix, accuracy that counts a
judge's grades is withheld unless `--judge-validated` is passed (decision 040).
**Defined after seeing the data.** The planned measures were accuracy and fabricated figures.
Reading the FinanceBench runs showed that the verifier's effect was on neither, but on figures
shown without a source, so this metric is exploratory: it describes these runs and was not a
prediction they confirmed.
**It is not independent of the verifier.** `tie_out` both decides what the verifier sends back
and measures this, so a large effect is expected if the repair round works at all. What it says
is that the mechanism does its job, at what cost, and how often a model leaves such numbers
when nothing checks it. An untraced number is not a false one: most of those read were right.
**Alternatives.** Report accuracy and fabrication only (true, and silent about the difference
a reader sees); count declared figures only (stricter, and quoted next to it in the review).

## 055. qwen3.5:9b runs on a sample of 80 test questions (2026-12-24)

**Decision.** The local model runs on 80 of the 400 TieOut-XBRL test questions, the seeded
sample `--limit 80` draws, with everything on and without the verifier. It is reported in its own
table, next to the Claude runs restricted to the same 80 questions, and never in the 400-question
one. Written before opening test for this model. What is compared: accuracy, false abstention,
fabricated figures and untraced answers, paired, with the verifier minus without it.
**Why.** Ten dev questions took 91 seconds each on the laptop (31 to 261). Three configurations
over 400 questions would take about 30 hours; two over 80 take about four. The verifier is what
the project is about, and a weak model is where it had most room to show an effect, so the
calculator ablation is the one left out.
**What it can show.** With 80 questions only large effects separate from zero. On those ten dev
questions qwen had 4 right, 3 wrong, 2 false abstentions and 1 answer it should have declined. The
three wrong ones give a verified amount where a ratio, a growth rate or a margin was asked, which
tie-out does not catch: it checks that a figure is true, not that it answers the question.
**Guard.** `tieout eval matrix` now refuses runs that planned different items unless `--shared`
restricts them to the common ones. The hash in a run's config covers the whole split and did not
catch it.
**Alternatives.** All 400 questions (days of laptop); dev only (no held-out number); a smaller
or hosted model (another model, or another bill).

## 056. First drafts graded by replay, and a hole in the undeclared-number check (2026-12-25)

**First drafts.** The verifier acts after the first draft, so two separate runs differ by its
effect and by the luck of two sets of drafts. In the qwen runs the verifier changed nothing in 64
of 80 questions, and those alone differ by six right answers. The saved responses of each full
run are therefore replayed with the verifier off (`--model replay:<run>/traces --no-verify`): the
same first drafts, graded by the same code, compared with the final answers of the same run. No
model is called and no new answer exists, but the runs go through the held-out gate and are in
`evals/final-runs.jsonl` as `replay-*`.
**Status of that comparison.** Added after seeing the qwen result, so it is exploratory. The
comparison declared in decision 055 stays the headline of its table.
**The hole.** `undeclared_figures` skipped any amount written after a hyphen, so a "-7.1%" typed
into the prose was neither tied out nor reported. Found reading the qwen answers. A scan of every
saved run with the corrected pattern finds one answer where a number went wholly unnoticed
(`xbrl-ups-growth-en`, qwen with the verifier on) and two of Haiku without the verifier that had
other numbers flagged already. No Claude figure changes; the untraced rate of qwen with the
verifier is 1 of 80, not 0.
**What was done.** Fixed after the last run on test, with unit tests. The tables stay as graded
and describe the code of the commit each run records; no test run is repeated.
**Alternatives.** Fix it and run qwen again (four hours for one answer, and test would be opened
twice for one configuration); leave the hole and only document it (the demo would show unchecked
negative numbers as if they were checked).

## 057. TieOut-XBRL is built as of 2026-12-07 (2026-12-25)

**Decision.** The generator ignores 10-Ks and facts filed after `AS_OF` (2026-12-07, the day
version 2 was built), so `scripts/build_xbrl_set.py --check` gives the committed set on any day
and from any machine. `--check` also reads the SEC responses already cached, never refreshing
them.
**How it came up.** After the last run of Phase 5 the check was run without
`TIEOUT_SEC_PINNED=true`. It downloaded again the companyfacts of the 40 companies, 155 lists of
filings and the ticker table, over the copies of 2026-12-06 and 2026-12-07, which had no backup,
and reported the set as different. The difference was Deere alone, which had since filed its 10-K
for fiscal 2026: seven questions, each in two languages. With the cutoff the set is identical.
**What it does not touch.** The results of Phase 5: every run and replay had ended before, and
answers and grades are kept with each run.
**What it does touch.** A new run reads newer lists of filings and facts than the Phase 5 runs
did. To compare configurations, run all of them on the same cache (decision 051), rather than a
new one against an old one.
**Alternatives.** Put the date in the agent's tools too, to replay the state of that day (more
code in the product for the sake of old runs); accept that the check fails as SEC data moves on
(the set could no longer be verified by anyone).

## 058. The demo is a static page of recorded answers (2026-12-25)

**Decision.** The public demo is HTML, CSS and one script on Cloudflare Workers static assets, fed by
`web/public/answers.json`. The answers are real runs of the agent (Haiku 5.5, verifier on), recorded
once. Visitors who want their own question run TieOut on their machine with their own key.
**Rules for the recording.** The 24 questions were written and committed before asking any
(`web/questions.json`). Each was asked once. All of them are on the page, whatever came out, unedited.
`web/review.json` adds a note where reading the answer against the filing found something wrong.
**Why.** It costs nothing to host, holds no key, and can't be used to spend anyone's credits. A page
that calls a model needs a Python backend (Cloudflare Containers, $5 a month) and has to take
visitors' keys, which is a risk to them for little gain: the answers would look the same.
**Why no framework.** The page shows one JSON file. It has no build step and no dependency to update.
**Alternatives.** Live questions with the visitor's key (above); choosing the best answers (it would
advertise something the agent doesn't do every time).

## 059. Table cells written with a minus sign (2026-12-25)

**The bug.** The reader of table numbers knew "(2)%" but not "-2%", so those cells were skipped. Nike
prints decreases with a minus, and a correct "-2%" came back `unverifiable`. Found reading the
recorded demo answers.
**What was done.** Fixed in `filings/numbers.py`, with unit tests. The altered-figures report is
unchanged: no altered figure comes back verified. The demo answer stays as recorded, with a note.
**What it touches.** The bug fails on the safe side: it can call a right figure unbacked, never the
reverse. In the logged final runs, no final figure written with a minus sign or in parentheses was
refused as not printed. Drafts the verifier sent back were not searched.
