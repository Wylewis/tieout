# Ablations: what the numbers mean

Read together with the generated tables: [TieOut-XBRL](ablation-tieout-xbrl.md), the same
[without Chevron, Deere and Target](ablation-tieout-xbrl-sensitivity.md) and
[FinanceBench](ablation-financebench.md). Every answer graded wrong, and every one counted as
fabricating a figure, was read against its reference. The tables stay as graded; what the
reading found is listed here, apart (decision 043).

## Short version

1. **No configuration invented figures, so the thesis as first stated is not shown.** In 2,400
   answers on TieOut-XBRL, with or without the verifier, no failure of Haiku 5.5 or Sonnet 5.5
   comes from a made-up amount: the nine wrong answers have the right one in a wrong format.
   The set is at its ceiling for both.
2. **What the verifier changes is whether a figure can be traced.** On FinanceBench, answers
   showing at least one number without a traced source go from 37.6% to 2.4% with Haiku. The
   metric was defined after seeing the runs and uses the verifier's own check (decision 054).
3. **On accuracy its effect is small and barely separable from zero:** +1.2 points [0.0, 2.5]
   for Haiku on TieOut-XBRL. All seven failures without it are answers submitted in a broken
   format, which the repair round usually fixes.
4. **The calculator helps Haiku on TieOut-XBRL** (+3.5 points [1.0, 6.2]), though only 7 of the
   16 failures without it are about computing. No gain shows for Sonnet or on FinanceBench.
5. **Haiku with both parts gets within half a point of Sonnet at a twelfth of the cost.**

## TieOut-XBRL test: every failure

| Run | Graded not right | What they are |
| --- | ---: | --- |
| Haiku, full | 2 | Both in a broken format: one stopped by the verifier (a false abstention), one that declines, with the `abstain` flag lost in the text |
| Haiku, no verifier | 7 | All in a broken format: in 5 the reader sees a placeholder for a missing figure, 2 decline with the flag lost |
| Haiku, no calculator | 16 | 8 in a broken format (4 stopped, 4 decline with the flag lost); 4 stopped because the derivation writes a power as `^`, which the calculator does not accept; 3 right growth rates without a percent sign in the figure; 1 that declines in words and never sets the flag |
| Sonnet, full | 0 | |
| Sonnet, no verifier | 1 | The right amount with "million" outside the figure |
| Sonnet, no calculator | 0 | |

- **The broken format** is one slip of Haiku's: it writes the list of figures inside the answer's
  text instead of in its own argument, mostly in Spanish. Every answerable draft it broke in
  these failures holds the reference value. 18 of the 400 final drafts have it without the
  verifier, 6 with it and 13 without the calculator. It was seen in the dev run too and left as
  it was.
- **The 0.4% of fabricated figures for Haiku without the verifier is a reading error of the
  oracle.** All of it comes from one broken Goldman Sachs answer, whose operating cash flows
  (-$45,154 million and -$13,212 million) are the reported ones, read without their dollar sign.
- **Without the calculator tool** the model still writes derivations, which TieOut recomputes. It
  loses the tool's description, which is where it learns which operators exist. That explains
  the `^` failures; the broken-format ones may be chance, so the +3.5 points are not all
  arithmetic.
- **Sensitivity check, fixed before the runs** (decision 045): without Chevron, Deere and Target
  the verifier's effect on Haiku's accuracy is +0.9 points [-0.3, 2.0] and the calculator's
  +2.9 [0.6, 5.2].

## FinanceBench, the 50 questions graded by code

| Haiku 5.5 | As graded | Right by content | Declined | Wrong |
| --- | ---: | ---: | ---: | ---: |
| full | 88% (44) | 48 | 2 | 0 |
| no verifier | 82% (41) | 48 | 0 | 2 |
| no calculator | 92% (46) | 49 | 0 | 1 |

The six points between the first two rows are format, not content:

- **Ratio or percent.** The reference is a plain ratio and the answer the same value as a
  percentage: the code compares units and grades it wrong. Questions `10420`, `03473`, `06272`
  and `10136`.
- **"days" inside the figure.** A number followed by that word is not readable as a figure, so
  the right value is graded wrong without the verifier, whose repair round removes the word.
  Questions `06655`, `10130` and `06247`.
- **Wrong by content:** `04103` without the verifier (a cash conversion cycle computed wrong;
  the full run gets it right), and `05718` in the runs that answer it, whose amount is the line
  of the cash flow statement and does not match the reference. It is counted as wrong here.
- **The verifier's cost:** it declined two questions, one of them (`10130`) with the right value
  in its draft.

The other 75 questions go almost all to a model judge. Their accuracy is not reported until the
judge is validated on 40 answers labeled by a person (decisions 040 and 052).

## Untraced numbers, FinanceBench, all 125 questions

| Haiku 5.5 | Answers with an untraced number | Counting declared figures only |
| --- | ---: | ---: |
| full | 2.4% (3) | 3 |
| no verifier | 37.6% (47) | 27 |
| no calculator | 4.0% (5) | 5 |

"Untraced" is not "false". Some are harmless ("1.0", "100%"), most of those read are amounts from
the filing typed without saying where they come from, and some are figures whose citation does not
contain them. The price of tracing them is 23% more model cost and three more questions declined
(5 of 125 against 2). The time is not comparable: the full run went first and indexed the
filings (median 21.3 s); with the index ready, the run without the calculator, verifier on,
took 11.7 s and the one without the verifier 10.7 s.
