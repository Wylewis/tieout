# I built a verifier to stop made-up numbers. The models weren't making any up.

Auditors *tie out* a report: they take each number and find where it comes from. TieOut is an agent
that answers questions about US-listed companies from their SEC filings and does that to its own
answers. Every figure is checked against the data the company reported (XBRL) or the text of the
filing, and if the figure that answers the question has no backing, the agent declines.

I expected this to show fewer invented figures and higher accuracy. I measured it, and that is not
what I found. This is what the verifier does, what it doesn't, and ten failures that taught me the
difference.

## How it works

The model never writes a number into its answer. It writes a placeholder and declares the figure
apart, with its source:

```text
answer:  Apple's revenue grew {f1} in fiscal 2025.
f1:      6.4%, computed as pct_change(rev24, rev25)
         rev24 = $391,035 million, AAPL revenue FY2024
         rev25 = $416,161 million, AAPL revenue FY2025
```

Code then checks each figure, with no model involved. A reported amount has to agree with XBRL
within half a unit of the last digit shown: "$391.0 billion" may be off by $50 million, and no
more. A computed one is recomputed from inputs that must check out themselves. What fails goes back
to the model once. If the key figure still fails, there is no answer.

Three choices matter more than the rest:

- **No tolerance in percent.** Accepting anything within 1% would verify wrong figures. In a set of
  3,409 figures altered on purpose (one digit, the wrong year, another company, the wrong scale),
  none comes back verified in XBRL.
- **XBRL has the last word.** If the data for that year disagrees, finding the number somewhere in
  the filing doesn't rescue it.
- **All arithmetic is exact decimal arithmetic in code**, with a small calculator that accepts a
  fixed list of operations and never runs the model's text as a program.

## How I measured it

- **TieOut-XBRL**, a set I built: 320 questions about 40 companies, each in English and Spanish,
  with exact answers computed by rules separate from the agent's own tools. 25 companies are held
  out for the final runs. One question in eight has no answer, on purpose.
- **FinanceBench**, 125 questions written by people, on real 10-K and 10-Q filings.
- **Ablations:** the same agent with everything on, without the verifier and without the calculator.
  Each configuration ran once on the final version of the held-out questions, and every such run is
  logged in the repo.
- **An independent check for invented figures**, which doesn't use the verifier it is judging.
- 95% intervals come from resampling companies, not questions, because questions about one company
  succeed and fail together.

## What came out

| Model | Without the verifier | With everything on | Questions |
| --- | --- | --- | ---: |
| Claude Haiku 5.5 | 98.2% [97.0, 99.2] | 99.5% [98.8, 100.0] | 400 |
| Claude Sonnet 5.5 | 99.8% [99.2, 100.0] | 100.0% [99.2, 100.0] | 400 |
| qwen3.5:9b, on a laptop | 58.8% [47.5, 69.7] | 47.5% [35.4, 59.0] | 80 |

**The thesis failed for the simplest reason.** In 2,400 answers, neither Claude model invented a
figure. With the right tools in reach there was nothing for the verifier to prevent.

**What it did do is make the numbers traceable.** On FinanceBench, 37.6% of Haiku's answers showed
at least one number without a traced source. With the verifier, 2.4% did. I chose that measure after
looking at the runs, so it describes them and proves nothing beyond them. And untraced isn't false:
most of those numbers were right.

**It made the weak model worse.** Two separate runs differ by luck too, so I graded the first draft
and the final answer of the same run. The verifier gave Haiku half a point [0.0, 1.2], gave Sonnet
nothing, and cost qwen 7.5 points [1.2, 15.4]. A verifier only reports a problem. The model has to
fix it, and a weak one breaks right answers trying.

**The cheap model was enough.** Haiku ended half a point behind Sonnet at a twelfth of the cost: a
tenth of a cent per question.

## Ten failures

### The model

**1. True, verified, and not the answer.** Asked for Apple's net margin in fiscal 2026, qwen
answered that it "fue de 132.175 millones de dólares%". That is Apple's net income, to the dollar,
with the right source. The verifier passed it. The margin, 27.6%, had been computed correctly and
declared; the sentence used the wrong placeholder. 26 of qwen's 29 wrong answers are of this kind,
and they are the clearest limit of the idea: tie-out checks that a figure is true, not that it
answers the question.

**2. The repair that broke a right answer.** Duke Energy's operating cash flow went from $12,328 to
$12,330 million, and qwen correctly wrote that it changed 0.0%, but typed the number instead of
declaring it. Told to declare it, it answered that the cash flow "varió un 12.328.000.000 dólares".

**3. Right, and declined anyway.** Boeing's current ratio is 1.19 and qwen had it. It declared the
two inputs without saying which company or concept they were, so the verifier couldn't check them,
and it sent the same thing back when asked again. The reader got no answer to a question the model
had solved. This is the price of the rule, and it was paid six times in 80 questions.

**4. A hundred times too big.** Without the verifier, qwen gave Target's annual growth over three
years as 17.6%. It was 0.18%. This is the kind of error the project was built for, and it is the
clearest one in all the final runs.

**5. The right sum with the wrong year.** Home Depot's year that ended in February 2025 is its fiscal
*2024*. Asked for it by its end date, qwen used fiscal 2025, and got a ratio to JPMorgan's revenue
of 0.90 where 0.87 was right. Both inputs are real. As in the first case, checking them wouldn't
have helped.

**6. An answer with its wiring showing.** In 18 of 400 answers without the verifier, Haiku closed the
answer early and wrote its list of figures inside the text. The reader of one about Goldman Sachs got
"pasó de [cifra faltante] a [cifra faltante]", followed by raw JSON. The figures in that JSON were
right. All of Haiku's failures without the verifier are of this kind, and most of what the verifier
gave Haiku is having sent these back.

### The tools around it

**7. One character.** Without the calculator, Haiku has to write its own formulas. It wrote Boeing's
growth rate as `((rev25 / rev22) ^ (1 / 3) - 1) * 100`. The result, 10.3%, was right, but in Python
`^` isn't a power, so TieOut couldn't recompute it and declined. Four of the 16 failures without the
calculator come from that character. So part of what I first read as "the calculator helps with
arithmetic" is that its description says how to write a power.

**8. The minus sign.** The verifier also looks for numbers typed into the sentence without being
declared. My pattern skipped anything after a hyphen, so "decreased by -7.1%" went through unchecked,
in an answer about UPS that looked fully checked. I found it by reading qwen's wrong answers one by
one; no test had it. It affected one answer of all the published runs. The same character failed the
other way in the demo: Nike's 10-K prints a decrease as "-2%", my table reader only knew "(2)%", and a
correct figure came back unverifiable. Both are fixed, and there are tests now.

### The evaluation

**9. Fourteen wrong answers that were mine.** My first baseline gave Sonnet 96.5%. Every one of its
14 errors was a mistake in my answer key. For Chevron's cash, for example, my rules had picked a tag
that includes restricted cash, $7,285 million, while the balance the question asked for is $6,293
million. Against the filings, Sonnet had all 400 right. I fixed the rules, rebuilt the set and ran
the baseline again.

**10. The same answer in the wrong costume.** On FinanceBench, code grades the numeric questions. If
the reference is a ratio and the answer is the same value as a percentage, the code says wrong. By
content, Haiku got 48 of 50 right both with and without the verifier; as graded, 44 and 41. The table
keeps the graded numbers and the review explains them. If I hadn't read the failures, I would have
announced a six-point gain that was formatting.

## What I'd do differently

- **Check the question, not only the figure.** In 20 of qwen's 29 wrong answers, the figure it had
  marked as *the answer* never appeared in the sentence. None of its right answers has that problem.
  It is a one-line rule, but I found it on held-out data, so it has to prove itself on other
  questions before it goes in.
- **Build a harder test first.** My set was at its ceiling for both Claude models before the first
  ablation. A good part of the budget went into confirming that easy questions are easy.
- **Pick the measure before the runs.** The most interesting number here, 37.6% to 2.4%, is one I
  chose afterwards, and I have to say so every time I use it.
- **Protect the data the runs read.** A check I ran at the end refreshed the cached SEC responses
  behind them. No result changed, but new runs can't be paired with the old ones. The question set
  now carries its own cut-off date, so at least that can be rebuilt by anyone, any day.

## What isn't measured

- 75 of the 125 FinanceBench questions need a model as judge. I don't report their accuracy, because
  no person has checked that judge yet.
- qwen ran on 80 questions, enough only to see large effects.
- My questions have one numeric answer each. They don't measure analysis, judgment or long reports.
- The verifier's effect was measured on one agent with one prompt.

The [tables](evidence/ablation-tieout-xbrl.md), the
[review of every failure](evidence/ablation-review.md) and the [decisions](DECISIONS.md), including
the ones that turned out wrong, are in the repo.
