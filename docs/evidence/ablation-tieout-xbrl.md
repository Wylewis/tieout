## tieout-xbrl test: 6 configurations, 400 items each

Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted. Cost: API-equivalent USD per question at list prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper and at least as accurate. Untraced: the answer shows a number tie-out does not trace to a source, which does not mean it is false.

| configuration | accuracy | false abstention | fabricated figures | answers with a fabricated figure | citation precision | untraced answers | $ / question | p50 s | Pareto |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5, full | 99.5% [98.8, 100.0] | 0.3% [0.0, 0.9] | 0.0% [0.0, 0.3] | 0.0% [0.0, 0.9] | 100.0% [99.7, 100.0] | 0.0% [0.0, 0.8] | $0.0010 | 6.0 | yes |
| Haiku 5.5, no verifier | 98.2% [97.0, 99.2] | 0.0% [0.0, 0.9] | 0.4% [0.0, 1.4] | 0.3% [0.0, 0.9] | 98.4% [97.5, 99.2] | 7.2% [4.5, 10.2] | $0.0010 | 5.8 | yes |
| Haiku 5.5, no calculator | 96.0% [93.2, 98.2] | 2.3% [0.9, 4.0] | 0.0% [0.0, 0.3] | 0.0% [0.0, 0.9] | 100.0% [99.7, 100.0] | 0.2% [0.0, 0.8] | $0.0010 | 5.2 |  |
| Sonnet 5.5, full | 100.0% [99.2, 100.0] | 0.0% [0.0, 0.9] | 0.0% [0.0, 0.3] | 0.0% [0.0, 0.9] | 100.0% [99.7, 100.0] | 0.0% [0.0, 0.8] | $0.0126 | 6.0 |  |
| Sonnet 5.5, no verifier | 99.8% [99.2, 100.0] | 0.0% [0.0, 0.9] | 0.0% [0.0, 0.3] | 0.0% [0.0, 0.9] | 99.9% [99.6, 100.0] | 2.2% [1.0, 3.5] | $0.0124 | 6.0 |  |
| Sonnet 5.5, no calculator | 100.0% [99.2, 100.0] | 0.0% [0.0, 0.9] | 0.0% [0.0, 0.4] | 0.0% [0.0, 0.9] | 100.0% [99.6, 100.0] | 0.0% [0.0, 0.8] | $0.0120 | 5.5 | yes |

Paired differences, with the part minus without it, over the items both runs graded:

| model: part | items | accuracy | false abstention | answers with a fabricated figure | untraced answers |
|---|---|---|---|---|---|
| Haiku 5.5: verifier | 400 | +1.2 pp [+0.0, +2.5] | +0.3 pp [+0.0, +0.9] | -0.2 pp [-0.8, +0.0] | -7.2 pp [-10.2, -4.5] |
| Haiku 5.5: calculator | 400 | +3.5 pp [+1.0, +6.2] | -2.0 pp [-3.7, -0.3] | +0.0 pp [+0.0, +0.0] | -0.2 pp [-0.8, +0.0] |
| Sonnet 5.5: verifier | 400 | +0.2 pp [+0.0, +0.8] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | -2.2 pp [-3.5, -1.0] |
| Sonnet 5.5: calculator | 400 | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] |

Runs: `final-haiku-test-full`, `final-haiku-test-noverify`, `final-haiku-test-nocalc`, `final-sonnet-test-v2-full`, `final-sonnet-test-v2-noverify`, `final-sonnet-test-v2-nocalc`.
