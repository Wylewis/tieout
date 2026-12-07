# TieOut: working notes for Claude Code

TieOut answers questions about US-listed companies from their SEC filings (10-K, 10-Q, 8-K) and
ties out every figure to SEC XBRL data or the exact filing text. Each figure is labeled
`verified_xbrl`, `found_in_text` or `unverifiable`, and the agent abstains when it cannot back
the figure that answers the question.

Current state: `docs/STATE.md`. Why things are the way they are: `docs/DECISIONS.md`.

## Commands

```bash
uv sync                                  # install (dev group included)
uv run pytest                            # offline tests; live SEC tests are deselected
uv run pytest -m live                    # real SEC calls; needs SEC_USER_AGENT in .env
uv run ruff check && uv run ruff format --check
uv run mypy                              # strict; checks src, tests and scripts
uv run pre-commit run --all-files        # every hook, gitleaks included
uv run tieout fact AAPL revenue FY2024   # CLI: filings | fact | frame | section
uv run tieout-mcp                        # the MCP server on stdio (what .mcp.json starts)
uv run python scripts/build_fixtures.py  # re-record tests/fixtures/sec (needs .env)
uv run python scripts/adversarial_report.py  # rewrite docs/evidence/tieout-adversarial.md
uv run --with edgartools==6.5.0 python scripts/crosscheck_sections.py  # Item boundary report
```

## Layout

- `src/tieout/sec/`: SEC client (User-Agent, 8 req/s limiter, retries, disk cache, offline
  mode), typed models of SEC JSON, `EdgarApi`.
- `src/tieout/xbrl/`: fiscal periods and calendar, concept aliases, `get_xbrl_fact`, `get_frame`.
- `src/tieout/filings/`: `search_filings`, the HTML / inline XBRL parser, `get_section`.
- `src/tieout/calc/`: `calculate`, exact `Decimal` arithmetic over an `ast` whitelist.
- `src/tieout/verify/`: `parse_quantity` (figures as written, EN/ES, with their precision) and
  `tie_out` (`TieOutChecker`: verified_xbrl / found_in_text / unverifiable, reason, evidence).
- `src/tieout/mcp_server/`: `tieout-mcp`, the six tools on the MCP SDK (`build_server`).
- `src/tieout/evals/`: evaluation sets; `adversarial.py` is the tie-out regression set.
- `src/tieout/cli.py`: Typer CLI over the same functions the MCP tools expose.
- `tests/unit/`: fast tests against fakes and synthetic documents.
- `tests/integration/`: the tools on recorded SEC responses (`tests/fixtures/sec`, cache
  layout, read offline). Only recorded scenarios exist: a new one needs a fixture rebuild.
- `tests/live/`: a few real SEC calls, deselected by default.
- `scripts/`: dev-time tools (fixture builder, edgartools cross-check, adversarial report).
- `.mcp.json`: registers `tieout-mcp` for Claude Code in this project.
- `docs/evidence/`: generated reports that back claims in `docs/STATE.md`.

## Rules

- **Never fabricate results.** A failed experiment is documented as it happened.
- **Every calculation in code, every number as `Decimal`.** JSON is parsed with
  `parse_float=Decimal`; no `float` anywhere in a value path.
- **SEC fair access.** Every request goes through `SecClient`: declared User-Agent, at most
  8 requests/second, a 403 is never retried. Never call SEC from tests outside `tests/live/`.
- **No secrets, no restricted data in git.** `.env` stays local (`.env.example` documents it).
  FinanceBench (CC BY-NC) is downloaded at runtime into the cache, never committed. SEC data is
  public domain and may be committed as fixtures.
- **English** for everything in the repo: code, comments, docs, commits, PRs.
- **Attribution: only Diego.** No `Co-Authored-By` trailers for Claude, no "Generated with
  Claude Code" lines in commits or PR bodies.
- **Git.** One branch and one PR per phase (`phase-N-short-name`), small Conventional Commits.
  Diego reviews and merges.
- **Phase close.** Tests, lint and types green; update `docs/STATE.md` (only what is done, with
  evidence) and `docs/DECISIONS.md`; report done and pending.
- **Typing.** `mypy --strict` must pass; no `Any` leaking out of the SEC JSON parsers.
- **Unicode in source.** Write non-ASCII characters as `\N{NAME}` escapes (`\N{EM DASH}`), so
  ruff's ambiguous-character checks stay quiet and diffs stay readable.
- **Fixtures are recorded, never hand-edited.** Change `scripts/build_fixtures.py` and rebuild.
- **Tie-out rules are fixed.** A figure agrees within half a unit of its last digit shown,
  never a percentage tolerance; an XBRL disagreement is final (DECISIONS 020-021). Every change
  to `verify/`, `xbrl/` or the parser keeps `tests/integration/test_tieout_adversarial.py`
  green: no altered figure may come back `verified_xbrl`.
- **Tool outputs stay small.** Results returned to a model are capped (sections are paginated
  at ~6k tokens) and carry provenance: URLs, accession numbers, exact periods.
