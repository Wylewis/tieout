# State

Only what is done and checked. Each entry says how it was checked.

## Phase 1: SEC ingestion, cache, XBRL tools (done, in review)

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
