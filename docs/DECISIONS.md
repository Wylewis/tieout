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
