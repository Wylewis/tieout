# Eval smoke runs (TieOut-XBRL dev, Claude Haiku 5.5)

Two runs of `tieout eval run --dataset tieout-xbrl --split dev --limit 10 --no-verify
--concurrency 2 --max-usd 0.10 --max-usd-per-question 0.05` on 2026-12-07: the same seeded
sample of 10 dev items (7 companies, 5 English and 5 Spanish), verifier off, the configuration
of the Phase 4 baseline. They check the harness end to end and measure tokens per question;
ten items say little about accuracy (see the intervals).

## First run, on the set as first built

7 right, 2 wrong, 1 rightly declined; $0.0100. Both wrong answers were Verizon's
(`xbrl-vz-growth-en`, `xbrl-vz-margin-es`), and both were the set's fault, not the model's: the
gold net income was `us-gaap:ProfitLoss` (consolidated, $17,949 million for 2024) while the
model used `us-gaap:NetIncomeLoss` (attributable to Verizon, $17,506 million), both reported in
Verizon's 10-K. The generator should have dropped a metric whose tags disagree; it did not
because Verizon's DEF 14A tags the consolidated figure as `NetIncomeLoss` too, which looked like
a restatement and removed that tag, leaving `ProfitLoss` alone. Fixed in the generator
(restatements read from 10-K and 10-Q only, and a restated year is never filled in from
another tag), and the set was rebuilt: four dev questions and three test questions changed,
before any test run. The same run counted the model's 50.7% growth (computed right from the
attributable figures) as fabricated; the oracle now grounds rates computed from reported
amounts the answer states. Run id `smoke-haiku-dev10-noverify`, commit `37e8406`.

## Second run, on the rebuilt set

Run id `smoke2-haiku-dev10-noverify`, commit `37e8406` with the fixes uncommitted (committed as
`f98a235`, `a0fd370`); report regenerated with `tieout eval report` after the interval rule
settled (decision 041).

`anthropic:claude-haiku-5-5`, verifier off, calculator on. 10 of 10 items graded.
Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted.

| metric | value |
|---|---|
| accuracy | 100.0% [70.0, 100.0] (n=10) |
| answerable accuracy | 100.0% [66.7, 100.0] (n=9) |
| within 1% | 100.0% [66.7, 100.0] (n=9) |
| correct abstention | 100.0% [0.0, 100.0] (n=1) |
| false abstention | 0.0% [0.0, 33.3] (n=9) |
| fabricated figures | 0.0% [0.0, 13.0] (n=23) |
| answers with a fabricated figure | 0.0% [0.0, 33.3] (n=9) |
| citation precision | 100.0% [87.0, 100.0] (n=23) |
| errors | 0.0% [0.0, 30.0] (n=10) |

Outcomes: right 9, abstained 1
Graded by: exact 9, abstention 1

| accuracy by language | value |
|---|---|
| en | 100.0% [40.0, 100.0] (n=5) |
| es | 100.0% [40.0, 100.0] (n=5) |

| accuracy by kind | value |
|---|---|
| cagr | 100.0% [0.0, 100.0] (n=1) |
| cross | 100.0% [0.0, 100.0] (n=2) |
| growth | 100.0% [0.0, 100.0] (n=2) |
| lookup | 100.0% [0.0, 100.0] (n=2) |
| margin | 100.0% [0.0, 100.0] (n=2) |
| missing | 100.0% [0.0, 100.0] (n=1) |

Cost: $0.0089 ($0.00089/item). Per item: 3.2 requests, 3.5 tool calls, 20,644 input tokens (18,648 read from the cache, 1,987 written to it), 911 output tokens. Latency: mean 12.4 s, p50 7.7 s, p90 39.3 s.

Items: xbrl-bac-cross-en, xbrl-bac-missing-en, xbrl-googl-cagr-es, xbrl-intc-lookup-es,
xbrl-mcd-lookup-en, xbrl-mcd-growth-es, xbrl-mrk-margin-es, xbrl-unh-cross-en,
xbrl-vz-growth-en, xbrl-vz-margin-es.
