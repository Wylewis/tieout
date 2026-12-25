## tieout-xbrl test, without CVX, DE, TGT: 6 configurations, 350 items each

Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted. Cost: API-equivalent USD per question at list prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper and at least as accurate. Untraced: the answer shows a number tie-out does not trace to a source, which does not mean it is false.

| configuration | accuracy | false abstention | fabricated figures | answers with a fabricated figure | citation precision | untraced answers | $ / question | p50 s | Pareto |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5, full | 99.4% [98.6, 100.0] | 0.3% [0.0, 1.0] | 0.0% [0.0, 0.4] | 0.0% [0.0, 1.0] | 100.0% [99.6, 100.0] | 0.0% [0.0, 0.9] | $0.0010 | 6.0 | yes |
| Haiku 5.5, no verifier | 98.6% [97.4, 99.4] | 0.0% [0.0, 1.0] | 0.5% [0.0, 1.6] | 0.3% [0.0, 1.0] | 98.6% [97.7, 99.5] | 7.1% [4.1, 10.8] | $0.0010 | 5.8 | yes |
| Haiku 5.5, no calculator | 96.6% [94.3, 98.6] | 2.3% [0.7, 3.9] | 0.0% [0.0, 0.4] | 0.0% [0.0, 1.0] | 100.0% [99.6, 100.0] | 0.0% [0.0, 0.9] | $0.0010 | 5.2 |  |
| Sonnet 5.5, full | 100.0% [99.1, 100.0] | 0.0% [0.0, 1.0] | 0.0% [0.0, 0.4] | 0.0% [0.0, 1.0] | 100.0% [99.6, 100.0] | 0.0% [0.0, 0.9] | $0.0128 | 6.0 |  |
| Sonnet 5.5, no verifier | 99.7% [99.1, 100.0] | 0.0% [0.0, 1.0] | 0.0% [0.0, 0.4] | 0.0% [0.0, 1.0] | 99.9% [99.6, 100.0] | 2.3% [1.1, 3.7] | $0.0125 | 6.0 |  |
| Sonnet 5.5, no calculator | 100.0% [99.1, 100.0] | 0.0% [0.0, 1.0] | 0.0% [0.0, 0.4] | 0.0% [0.0, 1.0] | 100.0% [99.6, 100.0] | 0.0% [0.0, 0.9] | $0.0121 | 5.6 | yes |

Paired differences, with the part minus without it, over the items both runs graded:

| model: part | items | accuracy | false abstention | answers with a fabricated figure | untraced answers |
|---|---|---|---|---|---|
| Haiku 5.5: verifier | 350 | +0.9 pp [-0.3, +2.0] | +0.3 pp [+0.0, +1.0] | -0.3 pp [-0.9, +0.0] | -7.1 pp [-10.8, -4.1] |
| Haiku 5.5: calculator | 350 | +2.9 pp [+0.6, +5.2] | -2.0 pp [-3.9, -0.3] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] |
| Sonnet 5.5: verifier | 350 | +0.3 pp [+0.0, +0.9] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | -2.3 pp [-3.7, -1.1] |
| Sonnet 5.5: calculator | 350 | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] |

Runs: `final-haiku-test-full`, `final-haiku-test-noverify`, `final-haiku-test-nocalc`, `final-sonnet-test-v2-full`, `final-sonnet-test-v2-noverify`, `final-sonnet-test-v2-nocalc`.
