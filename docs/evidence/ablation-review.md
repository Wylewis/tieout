# Ablations: what the numbers mean

Read together with the generated tables: [TieOut-XBRL](ablation-tieout-xbrl.md), the same
[without Chevron, Deere and Target](ablation-tieout-xbrl-sensitivity.md),
[FinanceBench](ablation-financebench.md) and
[qwen3.5:9b on 80 questions](ablation-qwen-sample.md). Every answer graded wrong, and every one counted as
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
3. **On accuracy its effect on Haiku is small and barely separable from zero:** +1.2 points
   [0.0, 2.5] between the two runs on TieOut-XBRL, +0.5 [0.0, 1.2] between the first drafts and
   the final answers of the same run (below). All seven failures without it are answers
   submitted in a broken format, which the repair round usually fixes. On Sonnet it has none.
4. **The calculator helps Haiku on TieOut-XBRL** (+3.5 points [1.0, 6.2]), though only 7 of the
   16 failures without it are about computing. No gain shows for Sonnet or on FinanceBench.
5. **Haiku with both parts gets within half a point of Sonnet at a twelfth of the cost.**
6. **With a weak model the verifier costs accuracy.** qwen3.5:9b loses 7.5 points [1.2, 15.4]
   between its own first drafts and its final answers, because it repairs badly.
7. **Verified is not the same as right.** 26 of qwen's 29 wrong answers with the verifier on show
   a true, verified amount in the place of the result asked.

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

## qwen3.5:9b, 80 questions of TieOut-XBRL test

A seeded sample, declared before opening test for this model (decision 055). It ran on a laptop,
at no cost, with a median of 54 seconds a question in the full configuration and 51 without the
verifier.

**The declared comparison.** With the verifier minus without it: accuracy -11.2 points
[-21.2, -1.4], false abstention +11.0 [4.1, 20.0], answers with an untraced number -20.0
[-27.0, -13.2], answers with a fabricated figure -1.2 [-5.8, 2.6].

**Part of the 11.2 is luck.** The verifier acts after the first draft, and in 64 of the 80
questions it changed nothing; the two runs still differ by six right answers there. Grading the
first drafts of the full run (replayed, no model called; decision 056, exploratory) isolates its
effect:

| Full run | First drafts correct | Final answers correct | Verifier's effect | Drafts sent back | Untraced, before and after |
| --- | ---: | ---: | --- | ---: | --- |
| qwen3.5:9b (80) | 55.0% (44) | 47.5% (38) | -7.5 points [-15.4, -1.2] | 16 | 20.0%, 0.0% (1 of 80, see the end) |
| Haiku 5.5 (400) | 99.0% (396) | 99.5% (398) | +0.5 points [0.0, 1.2] | 30 | 7.5%, 0.0% |
| Sonnet 5.5 (400) | 100.0% (400) | 100.0% (400) | 0.0 points | 7 | 1.8%, 0.0% |

Correct counts right answers and right refusals. Haiku repairs what it is told: of 30 drafts sent back, 27 were right and stayed right with their
figures traced, 2 broken ones became right and 1 was stopped. Sonnet kept its 7 right. The effect
on accuracy turns on whether the model can act on the report, not on the check itself.

What the repair round did to the 16 qwen drafts it sent back:

| First draft | Final answer | Questions |
| --- | --- | ---: |
| right | right, now traced | 4 |
| right | declined | 6 |
| right | wrong | 2 |
| wrong | right | 1 |
| wrong | declined | 2 |
| answered what should be declined | declined | 1 |

- **Right answers lost, 8.** The draft had the right number typed into the sentence, or declared
  without a source, with inputs tie-out could not check or with a derivation that gives another
  number. Asked to fix it, qwen either sent back the same problem, and the answer was stopped, or
  replaced the right number with one of its inputs. Six of the eight are in Spanish.
- **What the reader gets in exchange:** nearly every number shown is traced. It is not a better
  answer rate: of the questions it answers, 33 of 62 are right, against 40 of 71 first drafts.

**The wrong answers.** The same slip explains most of them in both runs: the answer shows an input
in the place of the result.

| | Full | No verifier |
| --- | ---: | ---: |
| Graded wrong | 29 | 28 |
| An input shown as the result ("the net margin was $132,175 million") | 26 | 22 |
| Right by content, in a format the grader does not take | 3 | 4 |
| A false number | 0 | 2 |

- **Why tie-out lets the first group through.** The amount is real and its source is right: it is
  `verified_xbrl`. Tie-out checks that a figure is true, not that it answers the question.
- **In 24 of the 26 the right result was there**, computed and declared as a figure, and the
  sentence used the placeholder of another one.
- **A check worth trying:** in 20 of the 29 the figure marked as the one that answers the
  question (`key`) never appears in the sentence. That happens in none of the 33 right answers of
  the same run and in none of the 1,121 answers of the Haiku and Sonnet runs with everything on
  (dev and test). Without the verifier it would also have flagged 5 right answers of qwen. It was
  found on test, so it is not in the agent: it has to be measured on dev first.
- **The two false numbers**, both without the verifier: a growth rate of 17.6% where the
  reference is 0.18%, and a ratio that uses the revenue of another year (0.90 for 0.87).
- **Format:** the amount without its dollar sign or scale, the percentage without its sign, a
  sentence that types the number instead of declaring it, the ratio next to two amounts also
  marked as the answer.
- **The fabricated figures of the table** are the 17.6% and three right numbers written without
  their unit, which the oracle cannot match (Home Depot's -17.6 percent; AT&T's 3,312 million and
  2.71%). The full configuration has only the first of those three.
- **Errors, 5 and 2.** In six the model failed three times to submit a valid answer; one used up
  its 25 requests. All happened before the verifier acts.

**A hole this reading found.** One answer with the verifier on shows "-7.1%", typed, with no
warning: the check for undeclared numbers skipped anything after a hyphen. The table says 0.0%
untraced for that configuration; it is 1 of 80. No answer of Haiku or Sonnet changes. Fixed after
the last run (decision 056).
