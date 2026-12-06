# State

Only what is done and checked. Each entry says how it was checked.

## Phase 1: SEC ingestion, cache, XBRL tools (in progress)

Last updated: 2026-12-05.

### Done

| Piece | What it does | Evidence |
| --- | --- | --- |
| Project scaffold | uv project, Python 3.12, ruff, `mypy --strict`, pytest, pre-commit (ruff, mypy, gitleaks), CI workflow | `uv run ruff check`, `uv run mypy`: clean |
| SEC client | Required User-Agent; 8 req/s limiter with no bursts; retries on 429/5xx with Retry-After; 403 and 404 never retried; SSRF guard (SEC hosts, https only) | `tests/unit/test_client.py`, `test_ratelimit.py` (100 calls on a fake clock: at most 8 in any one-second window, the 100th at 12.375 s) |
| Disk cache | gzip + sha256-checked entries; Archives kept forever, API 24 h, tickers 7 days, 404s remembered 24 h; offline mode raises on a miss | `tests/unit/test_cache.py`, `test_client.py` |
| EDGAR API | Ticker/CIK index, submissions with older pages, filing index pages, companyfacts, companyconcept, frames | `tests/unit/test_edgar.py` |
| `search_filings` | 10-K / 10-Q / 8-K by form and period year, amendments opt-in | `tests/unit/test_search.py` |
| `get_xbrl_fact` | Fiscal periods from the filings' own dates (not `fy`/`fp`), alias map for ~28 metrics, restatement policy (`latest` / `original`), alternatives and actionable hints on misses | `tests/unit/test_facts.py`, `test_periods.py` |
| `get_frame` | Cross-company values per calendar period; per-company concept priority; instant retry for balance-sheet items; ticker filter | `tests/unit/test_frames.py` |
| Filing parser | Inline XBRL facts (scale, sign, formats, dimensions, hidden header facts); Item sections for 10-K, 10-Q parts and 8-K items; TOC and page-artifact removal; statement tables with split `$ ( ) %` cells and scale from captions; F-pages joined to Item 8 | `tests/unit/test_parse.py` on synthetic documents |
| `get_section` | Item by number or name (`MD&A`, `Part II Item 1A`, `2.02`), exhibits (`EX-99.1`), pagination at ~6k tokens without splitting tables | `tests/unit/test_sections.py` |
| CLI | `tieout filings / fact / frame / section`, `--json`, `--offline` | `tests/unit/test_cli.py` |
| Fixture builder | Records the integration scenarios against SEC, trims JSON with numbers kept byte for byte | `tests/unit/test_build_fixtures.py` (trimming only; not run against SEC yet) |

Test run on 2026-12-05: 177 passed, 4 live tests deselected; line + branch coverage 96.4%
(`uv run pytest --cov=tieout`).

### Not done yet

- **Nothing has been run against the real SEC API.** It needs `SEC_USER_AGENT` in `.env`.
  Pending on that: the live tests (`uv run pytest -m live`), building `tests/fixtures/sec`,
  offline integration tests on ~10 real companies, and tuning the parser on real filings.
- Cross-check of Item boundaries against `edgartools` on ~20 filings (target: at least 90%
  overlap).
- Pre-commit hooks not yet run with `--all-files`; CI not yet run on GitHub.
