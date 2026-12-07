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

## 013. Claude access without paid API keys (open, decide before Phase 3)

**Context.** Diego's constraint: use his Claude Max subscription, no paid API providers.
**Option A (recommended).** The Max plan's included monthly API credits, claimed by linking a
Console organization; one agent loop (`pydantic-ai`) for every model, real cost numbers, and it
doesn't consume interactive Claude Code limits.
**Option B.** The Claude Agent SDK on the subscription login, locked down (no built-in tools,
strict MCP config, no settings or memory). Allowed for individual use, but thousands of eval
runs are a grey area, and Claude would run in a different loop than the open model, a confound
in the ablations.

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
