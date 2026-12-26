# TieOut: working notes for Claude Code

TieOut answers questions about US-listed companies from their SEC filings (10-K, 10-Q, 8-K) and
ties out every figure to SEC XBRL data or the exact filing text. Each figure is labeled
`verified_xbrl`, `found_in_text` or `unverifiable`, and the agent abstains when it cannot back
the figure that answers the question.

Current state: `docs/STATE.md`. Why things are the way they are: `docs/DECISIONS.md`.

## Commands

```bash
uv sync                                  # install (dev group included)
uv sync --extra agent --extra retrieval  # + pydantic-ai; + torch and sentence-transformers
uv sync --extra plots                    # + matplotlib, for the Pareto plot
uv run pytest                            # offline tests; live SEC tests are deselected
uv run pytest -m live                    # real SEC calls; needs SEC_USER_AGENT in .env
uv run ruff check && uv run ruff format --check
uv run mypy                              # strict; checks src, tests and scripts
uv run pre-commit run --all-files        # every hook, gitleaks included
uv run tieout ask "What was Apple's revenue growth in fiscal 2025?"   # the agent (Haiku 5.5)
uv run tieout ask "..." --model ollama:qwen3.5:9b --no-verify --no-calc  # backends, ablations
uv run tieout fact AAPL revenue FY2024   # CLI: filings | fact | frame | section | search
uv run tieout-mcp                        # the MCP server on stdio (what .mcp.json starts)
uv run tieout eval run --split dev --limit 10 --no-verify  # graded eval run; caps: $1 run, $0.10/q
uv run tieout eval report <run_id> [--against <run_id>]    # metrics, 95% intervals, paired deltas
uv run tieout eval matrix <run_id>... --out <file> --plot <stem>  # ablation table, Pareto plot
                                         # --kind, --exclude, --shared, --judge-validated
uv run tieout eval run --split <split> --no-verify --model replay:<cache>/evals/runs/<run_id>/traces
                                         # grade a full run's first drafts; calls no model (056)
uv run python scripts/judge_labels.py sheet <run_id>...  # 40 judged answers to label by hand
uv run python scripts/judge_labels.py agreement <run_id>...  # the judge against the labels
uv run python scripts/build_xbrl_set.py --check  # rebuild TieOut-XBRL in memory, compare (needs .env)
uv run python scripts/build_fixtures.py  # re-record tests/fixtures/sec (needs .env)
uv run python scripts/build_eval_smoke.py --run <run_id>  # re-record the CI eval smoke (needs .env)
uv run python scripts/adversarial_report.py  # rewrite docs/evidence/tieout-adversarial.md
uv run --with edgartools==6.5.0 python scripts/crosscheck_sections.py  # Item boundary report
uv run python scripts/build_financebench_map.py  # rewrite evals/data/financebench_filings.csv
uv run --extra retrieval python scripts/retrieval_recall.py  # docs/evidence/retrieval-recall.md
uv run python scripts/build_demo.py build  # web/public/answers.json from the recorded answers
npx wrangler dev --cwd web               # the demo page on localhost
npx wrangler deploy --cwd web            # publish it; needs Diego's OK and CLOUDFLARE_ACCOUNT_ID
```

## Layout

- `src/tieout/sec/`: SEC client (User-Agent, 8 req/s limiter, retries, disk cache, offline
  mode), typed models of SEC JSON, `EdgarApi`.
- `src/tieout/xbrl/`: fiscal periods and calendar, concept aliases, `get_xbrl_fact`, `get_frame`.
- `src/tieout/filings/`: `search_filings`, the HTML / inline XBRL parser, `get_section`.
- `src/tieout/calc/`: `calculate`, exact `Decimal` arithmetic over an `ast` whitelist.
- `src/tieout/verify/`: `parse_quantity` (figures as written, EN/ES, with their precision) and
  `tie_out` (`TieOutChecker`: verified_xbrl / found_in_text / unverifiable, reason, evidence).
- `src/tieout/retrieval/`: section-aware chunks, BM25, dense embeddings, RRF, reranking;
  `FilingSearcher` is `search_filing` (one index per filing, numpy on disk).
- `src/tieout/tool_args.py`: tool descriptions and argument types shared by MCP and the agent.
- `src/tieout/mcp_server/`: `tieout-mcp`, the seven tools on the MCP SDK (`build_server`).
- `src/tieout/agent/`: `Orchestrator` (draft, tie-out, one repair, abstain), backends
  (`anthropic:`, `ollama:`, `replay:`), the `submit_answer` schema, verifier, Spanish
  rendering of figures (`localize`), JSONL traces. Needs the agent extra.
- `src/tieout/evals/`: `adversarial.py` (tie-out regression set), `financebench.py` (loader
  and EDGAR mapping), `retrieval.py` (evidence alignment and recall@k), `xbrl_set.py`
  (TieOut-XBRL generator), `grading.py` (grading by code, fabricated-figure oracle, judge),
  `stats.py` (cluster bootstrap), `harness.py` (runs: resume, caps, retries, held-out gate),
  `report.py` (metrics and markdown), `matrix.py` (ablation matrix, paired effects, Pareto
  frontier), `pareto.py` (the plot, light and dark; plots extra), `labels.py` (the judge
  against labels written by a person). Runs live in `<cache>/evals/runs/<run_id>/`.
- `evals/data/`: our own committed eval data: the FinanceBench-to-EDGAR map and exclusions,
  TieOut-XBRL (`tieout_xbrl/dev.jsonl`, `test.jsonl`, `test.sha256`).
- `evals/final-runs.jsonl`: every run of a held-out split, appended by the harness.
- `src/tieout/cli.py`: Typer CLI: `ask`, and the same functions the MCP tools expose.
- `tests/unit/`: fast tests against fakes and synthetic documents.
- `tests/integration/`: the tools on recorded SEC responses (`tests/fixtures/sec`, cache
  layout, read offline). Only recorded scenarios exist: a new one needs a fixture rebuild.
- `tests/live/`: a few real SEC calls, deselected by default.
- `tests/fixtures/eval-smoke/`: the CI eval smoke: ten recorded dev answers (`traces/`, replayed
  with `replay:<folder>`), the SEC responses they need (`sec/`) and their grades.
- `scripts/`: dev-time tools (fixture builder, edgartools cross-check, adversarial report).
- `.mcp.json`: registers `tieout-mcp` for Claude Code in this project.
- `docs/evidence/`: generated reports that back claims in `docs/STATE.md`.
- `docs/writeup.md`: the article; `docs/tools.md`: the CLI tools, `tie_out` and the MCP server.
- `web/`: the demo. `questions.json` was fixed before asking; `public/` is what gets deployed;
  `public/answers.json` is generated, never edited; `review.json` holds the notes on the answers.

## Rules

- **Never fabricate results.** A failed experiment is documented as it happened.
- **Every calculation in code, every number as `Decimal`.** JSON is parsed with
  `parse_float=Decimal`; no `float` anywhere in a value path.
- **SEC fair access.** Every request goes through `SecClient`: declared User-Agent, at most
  8 requests/second, a 403 is never retried. Never call SEC from tests outside `tests/live/`.
- **No secrets, no restricted data in git.** `.env` stays local (`.env.example` documents it).
  FinanceBench (CC BY-NC) is downloaded at runtime into the cache, never committed; reports
  quote aggregate numbers and question ids only, never its text. SEC data is public domain and
  may be committed as fixtures.
- **Model spend.** Claude runs on Diego's Max-plan API credits through the `ant auth login`
  profile; never ask for or store a key. Haiku 5.5 is the default; any Sonnet or Opus run, and
  any run over a full eval split, needs Diego's OK with an estimated cost first. Tests never
  call a model: they use scripted `FunctionModel`s and `replay:`.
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
- **Comparable runs.** Runs compared with each other use `TIEOUT_SEC_PINNED=true`, so they read
  the SEC responses already cached (decision 051). Without it any command, scripts included,
  downloads them again over the old copies (decision 057). They also use the same items: `eval
  matrix` refuses a `--limit` run next to a full one unless `--shared` keeps the questions both
  have.
- **Held-out data.** Test splits (TieOut-XBRL test, all of FinanceBench) run only as final runs
  Diego approved, once per configuration; never tune anything on them. Never edit
  `evals/data/tieout_xbrl/test.*` by hand: rebuild with the script, and record a rebuild that
  changes the test file in `docs/STATE.md`.
- **Demo answers are shown as recorded.** Never re-ask a question to get a better answer, and never
  drop one: what is wrong goes in `web/review.json` (decision 058).
- **Fixtures are recorded, never hand-edited.** Change `scripts/build_fixtures.py` and rebuild.
- **Tie-out rules are fixed.** A figure agrees within half a unit of its last digit shown,
  never a percentage tolerance; an XBRL disagreement is final (DECISIONS 020-021). Every change
  to `verify/`, `xbrl/` or the parser keeps `tests/integration/test_tieout_adversarial.py`
  green: no altered figure may come back `verified_xbrl`.
- **Tool outputs stay small.** Results returned to a model are capped (sections are paginated
  at ~6k tokens) and carry provenance: URLs, accession numbers, exact periods.
