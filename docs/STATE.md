# State

Only what is done and checked. Each entry says how it was checked.

## Phase 2: calculator, tie-out, MCP server (done, in review)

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
