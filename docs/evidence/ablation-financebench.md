# FinanceBench with Haiku 5.5: verifier and calculator

125 of the 150 questions: the exclusions are listed in `evals/data/`, and the scope is in decision
052. The first table has the 50 questions graded by code. The second has all 125 without
accuracy, because a model judge grades most of the rest and nobody has validated it yet. The
`accuracy` that `evals/final-runs.jsonl` logs for these runs counts the judge's grades, so it is
not a result. What the failures are: [ablation-review.md](ablation-review.md).

The cost per question includes the judge's. The full run went first and indexed the filings, so
its time is not comparable with the other two.

## financebench test, metrics-generated only: 3 configurations, 50 items each

Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted. Cost: API-equivalent USD per question at list prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper and at least as accurate. Untraced: the answer shows a number tie-out does not trace to a source, which does not mean it is false.

| configuration | accuracy | false abstention | fabricated figures | answers with a fabricated figure | citation precision | untraced answers | $ / question | p50 s | Pareto |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5, full | 88.0% [77.3, 96.4] | 4.0% [0.0, 10.4] | n/a | n/a | 99.4% [97.9, 100.0] | 2.0% [0.0, 6.7] | $0.0018 | 17.0 |  |
| Haiku 5.5, no verifier | 82.0% [70.6, 92.7] | 0.0% [0.0, 6.0] | n/a | n/a | 90.5% [76.9, 98.2] | 24.0% [13.0, 35.6] | $0.0015 | 9.0 | yes |
| Haiku 5.5, no calculator | 92.0% [81.6, 100.0] | 0.0% [0.0, 6.0] | n/a | n/a | 99.0% [97.3, 100.0] | 4.0% [0.0, 10.0] | $0.0017 | 9.6 | yes |

Paired differences, with the part minus without it, over the items both runs graded:

| model: part | items | accuracy | false abstention | answers with a fabricated figure | untraced answers |
|---|---|---|---|---|---|
| Haiku 5.5: verifier | 50 | +6.0 pp [+0.0, +12.0] | +4.0 pp [+0.0, +10.4] | n/a | -22.0 pp [-33.3, -11.1] |
| Haiku 5.5: calculator | 50 | -4.0 pp [-9.6, +0.0] | +4.0 pp [+0.0, +10.4] | n/a | -2.0 pp [-8.9, +4.5] |

Runs: `final-haiku-financebench-full`, `final-haiku-financebench-noverify`, `final-haiku-financebench-nocalc`.

## financebench test: 3 configurations, 125 items each

Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted. Cost: API-equivalent USD per question at list prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper and at least as accurate. Untraced: the answer shows a number tie-out does not trace to a source, which does not mean it is false.

Accuracy is withheld: a model judge graded part of the answers and has not been validated against labels written by a person (decision 040).

| configuration | accuracy | false abstention | fabricated figures | answers with a fabricated figure | citation precision | untraced answers | $ / question | p50 s | Pareto |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5, full | n/a | 4.0% [0.8, 8.3] | n/a | n/a | 98.9% [97.5, 100.0] | 2.4% [0.0, 4.9] | $0.0024 | 21.3 |  |
| Haiku 5.5, no verifier | n/a | 1.6% [0.0, 3.8] | n/a | n/a | 86.2% [79.2, 92.3] | 37.6% [28.9, 46.0] | $0.0020 | 10.7 |  |
| Haiku 5.5, no calculator | n/a | 4.0% [0.8, 8.0] | n/a | n/a | 98.8% [97.7, 99.7] | 4.0% [0.9, 7.1] | $0.0023 | 11.7 |  |

Paired differences, with the part minus without it, over the items both runs graded:

| model: part | items | accuracy | false abstention | answers with a fabricated figure | untraced answers |
|---|---|---|---|---|---|
| Haiku 5.5: verifier | 125 | n/a | +2.4 pp [-0.9, +7.0] | n/a | -35.2 pp [-43.6, -26.9] |
| Haiku 5.5: calculator | 125 | n/a | +0.0 pp [-4.6, +4.3] | n/a | -1.6 pp [-4.9, +1.5] |

Runs: `final-haiku-financebench-full`, `final-haiku-financebench-noverify`, `final-haiku-financebench-nocalc`.
