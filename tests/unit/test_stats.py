"""Cluster bootstrap on synthetic data with known answers."""

from __future__ import annotations

import pytest

from tieout.evals.stats import cluster_bootstrap, paired_difference


def test_a_constant_metric_has_a_zero_width_interval() -> None:
    e = cluster_bootstrap([1.0] * 12, ["a", "b", "c"] * 4)
    assert (e.value, e.low, e.high, e.n, e.clusters) == (1.0, 1.0, 1.0, 12, 3)


def test_a_ratio_of_sums_weighs_items_by_their_denominators() -> None:
    e = cluster_bootstrap([1, 0, 3], ["a", "b", "c"], [2, 2, 8])
    assert e.value == pytest.approx(4 / 12)
    assert e.n == 12


def test_the_interval_is_reproducible_and_contains_the_estimate() -> None:
    values = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 1.0] * 5
    clusters = [f"c{i % 10}" for i in range(len(values))]
    first, second = cluster_bootstrap(values, clusters), cluster_bootstrap(values, clusters)
    assert first == second
    assert first.low <= first.value <= first.high


def test_correlated_items_widen_the_interval() -> None:
    """Ten companies all right, ten all wrong: twenty clusters of evidence, not two hundred."""
    values = [1.0] * 100 + [0.0] * 100
    by_company = [f"good{i // 10}" for i in range(100)] + [f"bad{i // 10}" for i in range(100)]
    by_item = [str(i) for i in range(200)]
    clustered = cluster_bootstrap(values, by_company)
    naive = cluster_bootstrap(values, by_item)
    assert clustered.value == naive.value == 0.5
    assert clustered.high - clustered.low > 2 * (naive.high - naive.low)


def test_a_paired_difference_is_second_minus_first() -> None:
    clusters = ["a", "a", "b", "b", "c", "c"]
    e = paired_difference([0, 0, 1, 0, 1, 0], [1, 1, 1, 1, 1, 0], clusters)
    assert e.value == pytest.approx(3 / 6)
    assert e.low >= 0


def test_mismatched_inputs_are_refused() -> None:
    with pytest.raises(ValueError, match="one cluster per value"):
        cluster_bootstrap([1.0, 0.0], ["a"])
    with pytest.raises(ValueError, match="same items"):
        paired_difference([1.0], [1.0, 0.0], ["a"])
    with pytest.raises(ValueError, match="sum to zero"):
        cluster_bootstrap([0.0, 0.0], ["a", "b"], [0.0, 0.0])
