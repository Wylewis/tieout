"""Confidence intervals by cluster bootstrap.

Questions about one company are not independent: a model that misreads a company's fiscal
calendar gets all of its questions wrong together. So the bootstrap resamples companies (each
item's cluster), not questions, with replacement, and recomputes the metric as a ratio of sums
over the resampled clusters. Intervals are percentile intervals of 10,000 resamples with a fixed
seed, so a report regenerates byte for byte.

A comparison of two configurations on the same items (paired) bootstraps the per-item
differences with the same cluster draws, which is what makes small differences detectable.

A proportion of 0% or 100% has no spread to resample, so its percentile interval would have no
width. Then the open side comes from the rule of three instead (95%: an event never seen in n
trials has a rate below 3/n), with n the items (or figures) counted. With no failure at all
there is no sign of failures clustering by company to correct for; counting companies instead
gave 210 right of 210 a wider interval ([80, 100] over 15 companies) than 208 of 210 got from
the bootstrap ([97.1, 100]).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

RESAMPLES = 10_000
SEED = 2026
LEVEL = 0.95


@dataclass(frozen=True)
class Estimate:
    value: float
    low: float
    high: float
    n: int  # items (denominator count)
    clusters: int

    def pct(self, places: int = 1) -> str:
        """'61.2% [55.0, 67.1]'"""
        return (
            f"{self.value * 100:.{places}f}% "
            f"[{self.low * 100:.{places}f}, {self.high * 100:.{places}f}]"
        )


def cluster_bootstrap(
    numerators: Sequence[float],
    clusters: Sequence[str],
    denominators: Sequence[float] | None = None,
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
    level: float = LEVEL,
    proportion: bool = True,
) -> Estimate:
    """sum(numerators) / sum(denominators) with a percentile interval over resampled clusters.

    Denominators default to 1 per item, which makes the estimate a mean. A `proportion` (each
    numerator between 0 and its denominator) at 0 or 1 gets the rule-of-three bound.
    """
    if len(numerators) != len(clusters):
        msg = "one cluster per value"
        raise ValueError(msg)
    den = [1.0] * len(numerators) if denominators is None else list(denominators)
    keys = sorted(set(clusters))
    index = {k: i for i, k in enumerate(keys)}
    num_sums = np.zeros(len(keys))
    den_sums = np.zeros(len(keys))
    for value, weight, cluster in zip(numerators, den, clusters, strict=True):
        num_sums[index[cluster]] += value
        den_sums[index[cluster]] += weight
    total = den_sums.sum()
    if total == 0:
        msg = "nothing to estimate: the denominators sum to zero"
        raise ValueError(msg)
    point = float(num_sums.sum() / total)
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(keys), size=(resamples, len(keys)))
    num = num_sums[draws].sum(axis=1)
    dens = den_sums[draws].sum(axis=1)
    ok = dens > 0
    stats = num[ok] / dens[ok]
    tail = (1 - level) / 2
    low, high = (float(x) for x in np.quantile(stats, [tail, 1 - tail]))
    if proportion and level == LEVEL:
        bound = min(1.0, 3 / float(total))
        if not num_sums.any():
            high = max(high, bound)
        elif np.array_equal(num_sums, den_sums):
            low = min(low, 1 - bound)
    return Estimate(point, low, high, round(float(total)), len(keys))


def paired_difference(
    first: Sequence[float],
    second: Sequence[float],
    clusters: Sequence[str],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
    level: float = LEVEL,
) -> Estimate:
    """Mean of (second - first) over the same items, resampling clusters."""
    if len(first) != len(second):
        msg = "a paired comparison needs the same items in both runs"
        raise ValueError(msg)
    diffs = [b - a for a, b in zip(first, second, strict=True)]
    return cluster_bootstrap(
        diffs, clusters, resamples=resamples, seed=seed, level=level, proportion=False
    )
