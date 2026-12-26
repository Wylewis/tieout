## tieout-xbrl test: 6 configurations, 80 items each

Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule of three over the items counted. Cost: API-equivalent USD per question at list prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper and at least as accurate. Untraced: the answer shows a number tie-out does not trace to a source, which does not mean it is false.

| configuration | accuracy | false abstention | fabricated figures | answers with a fabricated figure | citation precision | untraced answers | $ / question | p50 s | Pareto |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b (local), full | 47.5% [35.4, 59.0] | 11.0% [4.1, 20.0] | 1.5% [0.0, 4.7] | 1.6% [0.0, 5.3] | 100.0% [95.5, 100.0] | 0.0% [0.0, 3.8] | $0.0000 | 53.8 |  |
| qwen3.5:9b (local), no verifier | 58.8% [47.5, 69.7] | 0.0% [0.0, 4.1] | 3.4% [0.0, 9.5] | 2.7% [0.0, 7.0] | 88.0% [81.1, 94.4] | 20.0% [13.2, 27.0] | $0.0000 | 50.7 | yes |
| Haiku 5.5, full | 100.0% [96.2, 100.0] | 0.0% [0.0, 4.1] | 0.0% [0.0, 1.6] | 0.0% [0.0, 4.1] | 100.0% [98.4, 100.0] | 0.0% [0.0, 3.8] | $0.0010 | 5.8 | yes |
| Haiku 5.5, no verifier | 98.8% [96.1, 100.0] | 0.0% [0.0, 4.1] | 0.0% [0.0, 1.6] | 0.0% [0.0, 4.1] | 98.9% [97.1, 100.0] | 5.0% [1.2, 9.9] | $0.0009 | 5.7 | yes |
| Sonnet 5.5, full | 100.0% [96.2, 100.0] | 0.0% [0.0, 4.1] | 0.0% [0.0, 1.7] | 0.0% [0.0, 4.1] | 100.0% [98.3, 100.0] | 0.0% [0.0, 3.8] | $0.0123 | 6.0 |  |
| Sonnet 5.5, no verifier | 98.8% [96.2, 100.0] | 0.0% [0.0, 4.1] | 0.0% [0.0, 1.7] | 0.0% [0.0, 4.1] | 99.4% [98.1, 100.0] | 2.5% [0.0, 5.9] | $0.0120 | 5.9 |  |

Paired differences, with the part minus without it, over the items both runs graded:

| model: part | items | accuracy | false abstention | answers with a fabricated figure | untraced answers |
|---|---|---|---|---|---|
| qwen3.5:9b (local): verifier | 80 | -11.2 pp [-21.2, -1.4] | +11.0 pp [+4.1, +20.0] | -1.2 pp [-5.8, +2.6] | -20.0 pp [-27.0, -13.2] |
| Haiku 5.5: verifier | 80 | +1.2 pp [+0.0, +3.9] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | -5.0 pp [-9.9, -1.2] |
| Sonnet 5.5: verifier | 80 | +1.2 pp [+0.0, +3.8] | +0.0 pp [+0.0, +0.0] | +0.0 pp [+0.0, +0.0] | -2.5 pp [-5.9, +0.0] |

Runs: `final-qwen-test80-full`, `final-qwen-test80-noverify`, `final-haiku-test-full`, `final-haiku-test-noverify`, `final-sonnet-test-v2-full`, `final-sonnet-test-v2-noverify`.
