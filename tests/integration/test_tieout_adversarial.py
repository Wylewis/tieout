"""The adversarial tie-out set (`tieout.evals.adversarial`) on recorded SEC data.

True figures must verify and altered ones must never verify. `docs/evidence/tieout-adversarial.md`
is the same run, written by `scripts/adversarial_report.py`.
"""

from __future__ import annotations

from pathlib import Path

import anyio
import pytest

from tieout.config import Settings
from tieout.evals.adversarial import EXPECTED, Base, Tally, evaluate
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"

CITING_A_CONCEPT = [k for k in EXPECTED if not k.startswith("text_")] + ["text_wrong_year_cited"]
EXACT_REASON = [
    "scale_up",
    "scale_down",
    "sign_flip",
    "wrong_year",
    "other_company",
    "es_billon",
    "text_wrong_year_cited",
]
CLOSE_MISSES = ["plus_1pct", "minus_1pct", "tick_up", "tick_down"]


async def _evaluate() -> tuple[list[Base], dict[str, Tally]]:
    settings = Settings(
        _env_file=None, sec_user_agent="tieout-tests", cache_dir=FIXTURES, offline=True
    )
    async with SecClient(settings) as client:
        result = await evaluate(EdgarApi(client))
        assert client.network_requests == 0
        return result


@pytest.fixture(scope="module")
def tallies() -> dict[str, Tally]:
    """The whole set runs once per module (about a second)."""
    return anyio.run(_evaluate)[1]


def test_every_kind_is_exercised(tallies: dict[str, Tally]) -> None:
    assert set(tallies) == set(EXPECTED)
    assert all(t.cases >= 20 for t in tallies.values())


def test_every_true_figure_verifies(tallies: dict[str, Tally]) -> None:
    true = tallies["true"]
    assert true.statuses["verified_xbrl"] == true.cases


def test_no_altered_figure_verifies(tallies: dict[str, Tally]) -> None:
    false_verified = {
        kind: t.statuses["verified_xbrl"]
        for kind, t in tallies.items()
        if kind not in {"true", "text_true"}
    }
    assert sum(false_verified.values()) == 0, false_verified


def test_text_never_launders_a_figure_xbrl_contradicts(tallies: dict[str, Tally]) -> None:
    """A figure that cites a concept and period is judged by XBRL; the filing text cannot
    promote it to found_in_text, even when the wrong figure is printed in the cited 10-K."""
    for kind in CITING_A_CONCEPT:
        if kind != "true":
            assert tallies[kind].statuses["found_in_text"] == 0, kind


@pytest.mark.parametrize("kind", EXACT_REASON)
def test_each_error_gets_its_own_reason(tallies: dict[str, Tally], kind: str) -> None:
    t = tallies[kind]
    assert t.reasons[EXPECTED[kind]] == t.cases, t.reasons


@pytest.mark.parametrize("kind", CLOSE_MISSES)
def test_close_misses_are_contradicted(tallies: dict[str, Tally], kind: str) -> None:
    """A near miss can coincide with the value of another period (Apple's FY2024 net income
    +1% reads as its FY2021 net income); that is reported as period_mismatch, never verified."""
    t = tallies[kind]
    assert set(t.reasons) <= {"contradicted", "period_mismatch"}, t.reasons
    assert t.reasons["contradicted"] >= 0.9 * t.cases


def test_text_check_finds_printed_figures_and_rejects_rescaled_ones(
    tallies: dict[str, Tally],
) -> None:
    true = tallies["text_true"]
    assert true.statuses["found_in_text"] == true.cases
    for kind in ("text_scale_up", "text_scale_dropped"):
        assert tallies[kind].statuses["found_in_text"] == 0, kind
    # Text evidence knows no periods: a +1% figure can be another number the 10-K prints
    # (Coca-Cola's FY2024 EPS +1% is $2.48, its FY2022 EPS). Kept rare, and documented.
    plus = tallies["text_plus_1pct"]
    assert plus.statuses["found_in_text"] <= max(1, plus.cases // 20)
