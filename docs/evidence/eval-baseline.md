# Baseline: Claude Sonnet 5.5 on TieOut-XBRL, verifier off

The Phase 4 baseline: one model, `anthropic:claude-sonnet-5-5`, with the verifier off and the
calculator on, first on the dev split, then once on the held-out test split with `--final`.
Commands, run on 2026-12-07:

```bash
uv run tieout eval run --dataset tieout-xbrl --split dev --model anthropic:claude-sonnet-5-5 \
  --no-verify --concurrency 3 --max-usd 5.00 --max-usd-per-question 0.20 \
  --run-id baseline-sonnet-dev-noverify
uv run tieout eval run --dataset tieout-xbrl --split test --final --model anthropic:claude-sonnet-5-5 \
  --no-verify --concurrency 3 --max-usd 6.50 --max-usd-per-question 0.20 \
  --run-id final-sonnet-test-noverify
```

With the verifier off the agent's draft is the answer; tie-out runs afterwards only to audit
citations, and its statuses change nothing. Reports are regenerated with `tieout eval report`.

Both runs used version 1 of TieOut-XBRL (test lock `b6c4a2a3...`). The review below found
seven test questions with wrong gold; the rules were then fixed and the set rebuilt as version
2 (decision 044), so these numbers do not pair with runs on version 2.

## Dev split (240 items, 15 companies)

Run id `baseline-sonnet-dev-noverify`, commit `783ca4b`.

`anthropic:claude-sonnet-5-5`, verifier off, calculator on. 240 of 240 items graded.
Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted.

| metric | value |
|---|---|
| accuracy | 99.2% [97.5, 100.0] (n=240) |
| answerable accuracy | 99.0% [97.1, 100.0] (n=210) |
| within 1% | 100.0% [98.6, 100.0] (n=210) |
| correct abstention | 100.0% [90.0, 100.0] (n=30) |
| false abstention | 0.0% [0.0, 1.4] (n=210) |
| fabricated figures | 0.3% [0.0, 1.1] (n=572) |
| answers with a fabricated figure | 1.0% [0.0, 2.9] (n=210) |
| citation precision | 99.1% [97.9, 100.0] (n=567) |
| errors | 0.0% [0.0, 1.2] (n=240) |

Outcomes: right 208, abstained 30, wrong 2
Graded by: exact 210, abstention 30

| accuracy by language | value |
|---|---|
| en | 99.2% [97.5, 100.0] (n=120) |
| es | 99.2% [97.5, 100.0] (n=120) |

| accuracy by kind | value |
|---|---|
| cagr | 100.0% [90.0, 100.0] (n=30) |
| change | 100.0% [90.0, 100.0] (n=30) |
| cross | 100.0% [90.0, 100.0] (n=30) |
| growth | 100.0% [90.0, 100.0] (n=30) |
| lookup | 100.0% [90.6, 100.0] (n=32) |
| margin | 92.9% [78.6, 100.0] (n=28) |
| missing | 100.0% [90.0, 100.0] (n=30) |
| ratio | 100.0% [90.0, 100.0] (n=30) |

Cost: $2.8523 ($0.01188/item). Per item: 2.9 requests, 2.8 tool calls, 17,362 input tokens (15,809 read from the cache, 1,546 written to it), 642 output tokens. Latency: mean 6.4 s, p50 5.6 s, p90 7.5 s.

### What went wrong on dev

- **Two wrong answers, one cause: truncation.** PepsiCo's fiscal 2024 gross margin is
  50,110 / 91,854 = 54.554%, so 54.6% at one decimal; the model wrote "about 54.5%" in English
  and "54,5 %" in Spanish (`xbrl-pep-margin-en`, `-es`). The same two figures are the two the
  oracle counts as fabricated: 54.5% is not within half a unit of the last digit (0.05) of any
  value it can ground. The rule stays: a figure stated at one decimal is held to that decimal.
- **Five figures not backed by tie-out** (citation precision 562 of 567; reasons from re-running
  the audit offline on the saved drafts). Two are the PepsiCo margins (`calc_mismatch`:
  recomputed 54.553966). Two are decreases stated as magnitudes, the sign in words: Bank of
  America's operating cash flow "$8,805 million used" (`sign_mismatch`: XBRL -8,805 million) and
  PepsiCo's operating cash flow "decreased by $935 million" (`calc_mismatch`: the declared
  derivation `b - a` gives -935 million). One rescales inside its derivation: Merck's
  `(ni23 - ni22)/1000000 * -1` gives 14,154 dollars against "$14,154 million" (the inputs are
  read as full amounts, so dividing by a million is wrong). The grader reads a decrease from
  the prose (decision 038) and counts the three changes right. With the verifier on, each goes
  to repair, and may end in an abstention: a false-abstention risk to measure in Phase 5.
- **A unit written twice** in two answers ("$14,154 million [1] million": `xbrl-mrk-change-en`,
  `xbrl-intc-change-en`): the draft put a unit after a placeholder whose figure already carries
  it. Cosmetic, not graded.
- **Every question to decline was declined** (30 of 30), and no answerable question was
  declined.

## Test split (400 items, 25 companies), final run

Run id `final-sonnet-test-noverify`, commit `17a58a9`, logged in `evals/final-runs.jsonl`. Run once;
nothing changed between the dev run and this one but the interval rule (decision 041).

`anthropic:claude-sonnet-5-5`, verifier off, calculator on. 400 of 400 items graded.
Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted.

| metric | value |
|---|---|
| accuracy | 96.5% [92.5, 99.5] (n=400) |
| answerable accuracy | 96.0% [91.4, 99.4] (n=350) |
| within 1% | 96.0% [91.4, 99.4] (n=350) |
| correct abstention | 100.0% [94.0, 100.0] (n=50) |
| false abstention | 0.0% [0.0, 0.9] (n=350) |
| fabricated figures | 0.7% [0.0, 2.1] (n=884) |
| answers with a fabricated figure | 1.1% [0.0, 3.4] (n=350) |
| citation precision | 97.9% [96.5, 99.1] (n=873) |
| errors | 0.0% [0.0, 0.8] (n=400) |

Outcomes: right 336, abstained 50, wrong 14
Graded by: exact 350, abstention 50

| accuracy by language | value |
|---|---|
| en | 96.5% [92.5, 99.5] (n=200) |
| es | 96.5% [92.5, 99.5] (n=200) |

| accuracy by kind | value |
|---|---|
| cagr | 100.0% [92.5, 100.0] (n=40) |
| change | 96.0% [88.0, 100.0] (n=50) |
| cross | 94.1% [82.4, 100.0] (n=34) |
| growth | 100.0% [94.0, 100.0] (n=50) |
| lookup | 91.1% [76.9, 100.0] (n=90) |
| margin | 94.7% [84.2, 100.0] (n=38) |
| missing | 100.0% [94.0, 100.0] (n=50) |
| ratio | 100.0% [93.8, 100.0] (n=48) |

Cost: $5.4081 ($0.01352/item). Per item: 3.1 requests, 3.0 tool calls, 20,575 input tokens (18,531 read from the cache, 2,036 written to it), 656 output tokens. Latency: mean 9.0 s, p50 5.9 s, p90 8.6 s.

### What went wrong on test

**All 14 wrong answers are the set's fault.** Seven questions, each asked in English and in
Spanish, have a gold answer that measures something other than what the question asks. In
each, the model gave the figure the company reports for the question as worded:

| question | asks | gold (tag) | model's answer |
| --- | --- | --- | --- |
| `xbrl-cvx-lookup2` | Chevron's cash and cash equivalents, 2025-12-31 | $7,285M (`CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents`, restricted cash included) | $6,293M, from the 10-K's own table of cash and restricted cash |
| `xbrl-cvx-lookup3` | the same, 2024-12-31 | $8,262M (same tag) | $6,781M (same table) |
| `xbrl-cvx-lookup4` | the same, 2021-12-31 | $6,795M (same tag) | $5,640M (`CashAndCashEquivalentsAtCarryingValue`, `verified_xbrl`) |
| `xbrl-tgt-lookup` | Target's cash and cash equivalents, 2019-02-02 | $359M (`us-gaap:Cash`, cash alone) | $1,556M, the balance sheet line |
| `xbrl-duk-change` | change in Duke Energy's revenue, 2024 to 2025 | $1,691M (`RevenueFromContractWithCustomerIncludingAssessedTax`) | $1,880M, total operating revenues (`RegulatedAndUnregulatedOperatingRevenue`) |
| `xbrl-duk-margin` | Duke Energy's operating margin, 2025 | 27.2% (same narrow revenue) | 26.8% (total operating revenues) |
| `xbrl-de-cross` | Deere's revenue over Duke Energy's, 2025 | 1.44 (same narrow revenue) | 1.42 (total operating revenues) |

Three gaps in the generator let these through (all three fixed afterwards, decision 044):

1. **Tags that are not the same quantity were aliases.** The `cash` metric takes
   `CashAndCashEquivalentsAtCarryingValue`, `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents`
   and `Cash`. Only the first is cash and cash equivalents: the second adds restricted cash,
   the third leaves out the equivalents.
2. **The agreement check missed values reported only as comparatives.** Tags must agree
   (decision 037), but the check compares only the value each tag reports for the current
   period of a year's own 10-K. Chevron tagged `CashAndCashEquivalentsAtCarryingValue` for
   2021-12-31 only in its next two 10-Ks, as the prior-year column, and not after mid-2024;
   Target's own fiscal 2018 10-K tagged only `Cash` for that year end, and the restricted-cash
   total appeared in its later 10-Qs and 10-Ks. Comparing every
   10-K and 10-Q value for the same period flags `cvx-lookup4` and `tgt-lookup`, and three more
   questions whose gold is the primary tag and right (`mrk-change`, `mrk-margin`: `ProfitLoss`
   includes noncontrolling interests; `cop-lookup2`: income available to common
   stockholders), which the stricter check would drop too.
3. **`revenue` lacked the utilities' tag.** Duke Energy reports total operating revenues as
   `RegulatedAndUnregulatedOperatingRevenue`, which is not a candidate, so the generator fell
   back to revenue from contracts with customers, which leaves out Duke's other revenues.

The agent's own `get_xbrl_fact` resolves metrics through the same alias map
(`src/tieout/xbrl/concepts.py`): asked for Chevron's `cash` in fiscal 2025 it returns the
restricted-cash total, and Duke's `revenue` the narrower figure. The model answered
`xbrl-duk-cagr` from that narrower figure (graded right, against gold built the same way) and
used total operating revenues in its three other Duke answers.

Two questions graded right are doubtful too: `xbrl-duk-cagr` (the narrow revenue) and
`xbrl-jpm-lookup2`, which asks JPMorgan's cash and cash equivalents, a line JPMorgan does not
report; its gold is the restricted-cash total, and the model said so in its answer.

Read against what the filings report for the questions as worded, the model answered all 400
items right. On accuracy, TieOut-XBRL does not separate configurations of Sonnet 5.5: its
test errors are the set's.

**Six "fabricated" figures, all correct.** The oracle flags six figures in four answers:
Chevron's $6,293M and $6,781M, printed in the 10-K but in no companyfacts value. The oracle
grounds a figure only in values from companyfacts (any tag, any year, which makes it
lenient), so a correct figure printed only in the filing's text counts as fabricated: it is
not a pure lower bound. It flags no other figure in this run.

**18 figures not backed by tie-out** (citation precision 855 of 873; reasons from re-running
the audit offline on the saved drafts):

- **9 declared wrongly by the agent, in answers that were right.** Six derivations divide by a
  million while their inputs are read as full amounts, so the recomputed value is a millionth
  of the figure (`hd-change` en and es, `cop-change-en`, `csco-change-es`, `jpm-change-en`,
  `wmt-change-en`); one does that and flips the sign (`de-change-es`); two state a decrease as
  a magnitude (`ups-change-es`: "601 millones" against `b - a` = -601 million; `ba-growth-en`:
  an operating loss written as $1,975 million against XBRL -1,975 million).
- **9 correct figures tie-out does not find in the filing:** Chevron's cash table (4 figures),
  Target's balance sheet (2), Deere's income statement and segment table (2, and a margin
  computed from them). Target states the scale in a header cell, "(millions, except
  footnotes)", that the table parser does not read as a scale, so "$1,556" reads as $1,556;
  Chevron's and Deere's tables show no scale of their own. Their financial statements also
  come after the last Item heading the parser recognizes, so it files them under Item 14
  (Chevron) and Item 16 (Deere).

With the verifier on, the first nine would go to repair. The second nine would leave right
answers unverifiable and their questions declined: false abstentions caused by the verifier,
which Phase 5 has to measure, or fix first on dev.

**Every question to decline was declined** (50 of 50), and no answerable question was declined.

## Cost

Dev $2.8523 ($0.0119 a question), test $5.4081 ($0.0135): $8.26 for the baseline, of the
$12 approved. Test questions cost more where the answer needed the filing's text (Chevron,
Duke, Deere: up to $0.045 and 190 s) rather than an XBRL value.
