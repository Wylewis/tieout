# TieOut

**An agent that answers questions about US-listed companies from their SEC filings, and checks
every figure it states before showing it.** Each number is labeled *verified in XBRL*, *found in
the filing text* or *unverifiable*, with a link to its source. If the figure that answers the
question has no backing, it gives no answer.

[![The demo: a question about NVIDIA is picked, the answer shows the source of each number, the same number appears in the SEC filing, and a question with no backing gets no answer](docs/img/demo.gif)](https://tieout.botifyservice.workers.dev)

**[Try the demo](https://tieout.botifyservice.workers.dev)** ·
[Write-up: ten failures and what they taught me](docs/writeup.md) ·
[Resumen en español](README.es.md)

## Results

I built it to show that checking every figure lowers invented numbers and raises accuracy. I
measured it, and it was half true:

| 400 held-out questions, 25 companies | Accuracy (95% interval) | Answers with an untraced number | Cost per question |
| --- | --- | ---: | ---: |
| **Haiku 5.5, everything on** | **99.5%** [98.8, 100.0] | **0.0%** | **$0.0010** |
| Haiku 5.5, no verifier | 98.2% [97.0, 99.2] | 7.2% | $0.0010 |
| Haiku 5.5, no calculator | 96.0% [93.2, 98.2] | 0.2% | $0.0010 |
| Sonnet 5.5, everything on | 100.0% [99.2, 100.0] | 0.0% | $0.0126 |
| Sonnet 5.5, no verifier | 99.8% [99.2, 100.0] | 2.2% | $0.0124 |
| Sonnet 5.5, no calculator | 100.0% [99.2, 100.0] | 0.0% | $0.0120 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/evidence/ablation-tieout-xbrl-pareto-dark.png">
  <img alt="Accuracy against cost per question for the six configurations. Haiku 5.5 with verifier and calculator reaches 99.5% at $0.001; Sonnet 5.5 is between 99.8% and 100% at about $0.012." src="docs/evidence/ablation-tieout-xbrl-pareto-light.png" width="720">
</picture>

- **There were no invented figures to lower.** With these tools neither Claude model made one up,
  with or without the verifier.
- **Figures became traceable.** On FinanceBench, answers showing at least one number without a
  traced source went from 37.6% to 2.4% with Haiku. I chose this measure after seeing the runs, and
  untraced does not mean false.
- **Accuracy moved little:** +0.5 points [0.0, 1.2] for Haiku from first draft to final answer, and
  nothing for Sonnet.
- **A weak model got worse.** qwen3.5:9b, running on a laptop, lost 7.5 points [1.2, 15.4] on 80
  questions: told to fix a figure, it broke right answers more often than it repaired wrong ones.
- **The cheap model is enough here:** half a point below Sonnet at a twelfth of the cost.

Every wrong answer was read one by one: [review](docs/evidence/ablation-review.md). Tables:
[TieOut-XBRL](docs/evidence/ablation-tieout-xbrl.md),
[qwen](docs/evidence/ablation-qwen-sample.md),
[FinanceBench](docs/evidence/ablation-financebench.md).

## How it works

```mermaid
flowchart TD
    Q([Question, in English or Spanish]) --> M[Model]
    M <-->|asks for data| T["Tools, also served over MCP<br/>filings, sections, search, XBRL facts, calculator"]
    T <--> S["SEC client<br/>8 requests per second, disk cache"]
    S <--> E[(SEC EDGAR)]
    M -->|"draft: placeholders, and each figure<br/>declared with its source"| V{"Tie-out<br/>code only, no model"}
    V <-->|reported values| S
    V -->|"what failed, once"| M
    V -->|every key figure backed| A([Answer, each figure with its status and link])
    V -->|key figure still not backed| N([No answer, and why])
```

- **The model never writes a number into its answer.** It leaves a placeholder and declares the
  figure apart. Digits typed into the text are flagged.
- **A figure agrees within half a unit of its last digit, never within a percentage.** "$391.0
  billion" may be off by $50 million. Of 3,409 figures altered on purpose, none comes back verified
  ([report](docs/evidence/tieout-adversarial.md)).
- **XBRL has the last word.** If the reported value disagrees, finding the number elsewhere in the
  filing doesn't rescue it.
- **Growth rates, margins and ratios are recomputed** from inputs that must check out themselves, in
  exact decimal arithmetic.

The reasons behind each choice, wrong turns included, are in [DECISIONS.md](docs/DECISIONS.md).

## Run it

You need [uv](https://docs.astral.sh/uv/) and either an Anthropic API key or a local model in
[Ollama](https://ollama.com).

```bash
git clone https://github.com/Wylewis/tieout && cd tieout
uv sync --extra agent && cp .env.example .env   # add your name, email (the SEC asks for them) and key
uv run tieout ask "What was Apple's revenue growth in fiscal 2025?"
```

```text
Apple's revenue grew 6.4% [1] in fiscal 2025, from $391,035 million [2] in fiscal 2024 to
$416,161 million [3] in fiscal 2025.

Sources:
[1] 6.4%: verified in XBRL. calculated: pct_change(rev24, rev25); rev24 = 391,035,000,000,
    rev25 = 416,161,000,000
[2] $391,035 million: verified in XBRL. us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax,
    FY2024 (2023-10-01..2024-09-28), 10-K filed 2026-11-03 https://www.sec.gov/Archives/...
[3] $416,161 million: verified in XBRL. ...
```

`--model ollama:qwen3.5:9b` uses the local model. `--extra retrieval` adds embeddings and a reranker
to the search. The tools also work [from the terminal and from any MCP client](docs/tools.md);
Claude Code picks them up from [`.mcp.json`](.mcp.json).

## Reproduce the evals

The first row of the table, in one command (about $0.41 with Haiku; it stops at $1):

```bash
uv run tieout eval run --split test --final
```

Without a key, ten recorded answers replayed and graded offline, as CI does on every pull request:

```bash
uv run pytest tests/integration/test_eval_smoke.py
```

- **[TieOut-XBRL](evals/data/tieout_xbrl)** is mine: 320 questions about 40 companies, each in
  English and Spanish, with exact answers computed by rules separate from the agent's tools. One in
  eight has no answer. The 25 test companies are locked by hash and used only in
  [logged runs](evals/final-runs.jsonl).
- **FinanceBench:** 125 of its 150 questions, downloaded when needed and not included here
  (CC BY-NC).
- Invented figures are counted by a check that doesn't use the verifier. Intervals resample
  companies, not questions.

A new run reads today's SEC data, so expect small differences from the table.

## Limitations

- **Verified is not the same as right.** Tie-out checks that a figure is true, not that it answers
  the question. 26 of qwen's 29 wrong answers show a true figure in the wrong place, such as net
  income where the margin was asked.
- **The questions are easy for strong models.** Both Claude models are near the ceiling, so this set
  can't separate them.
- **Most of FinanceBench has no accuracy here.** 75 of its 125 questions need a model as judge, and no
  person has checked that judge yet. The 50 graded by code give 88% [77.3, 96.4].
- **qwen ran on 80 questions,** enough only for large effects.
- **10-K, 10-Q and 8-K only.** Figures in images, presentations or calls are out of reach.
- **The demo shows recorded answers.** It calls no model.

## What I'd change

- **Check the sentence too.** In 20 of qwen's 29 wrong answers, the figure it had marked as *the
  answer* never appeared in the text. None of its right answers has that problem. I found the rule on
  held-out data, so it has to prove itself on other questions first.
- **Build a harder test before the ablations,** so the budget goes to questions that can fail.
- **Pick every measure before the runs.** The strongest number here was chosen afterwards.

More in the [write-up](docs/writeup.md).

## Development

```bash
uv run pytest                      # offline, no key, no network
uv run ruff check && uv run mypy   # mypy --strict
```

Tests use real SEC responses, recorded once. The parser agrees with the SEC's own extraction on 646
values from five filings, and its section limits with edgartools on 95.3% of 322 sections
([report](docs/evidence/section-crosscheck.md)). [STATE.md](docs/STATE.md) lists what is done and how
each part was checked.

## License

MIT. SEC EDGAR data is in the public domain. Not affiliated with the SEC, and not investment advice.
