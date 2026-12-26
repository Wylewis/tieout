"""TieOut-XBRL: fiscal years, which values become gold, the gold math, and the committed set."""

from __future__ import annotations

import shutil
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.helpers import company_facts, fact
from tieout.evals.xbrl_set import (
    DATA_DIR,
    FLOW,
    INSTANT,
    PER_COMPANY,
    Annual,
    CompanyData,
    Split,
    XbrlItem,
    annual_values,
    build_items,
    cagr,
    end_dates_ok,
    file_hash,
    filed_by,
    fiscal_labels,
    held_out_intact,
    lock_path,
    pct_change,
    ratio,
    read_items,
    share,
    split_path,
    write_items,
)
from tieout.sec.models import CompanyFacts, Filing, parse_company_facts
from tieout.xbrl.concepts import METRICS

UNITS = {m.name: m.unit for m in METRICS}
CIK = 1234


def ends(n: int = 4, last: int = 2024) -> list[date]:
    """Fiscal years ending September 30, oldest first."""
    return [date(last - n + 1 + k, 9, 30) for k in range(n)]


def tenk(end: date, filed_year: int | None = None) -> Filing:
    year = filed_year or end.year
    return Filing(
        cik=CIK,
        accession_number=f"0000000000-{year % 100:02d}-000001",
        form="10-K",
        filing_date=date(year, 11, 1),
        report_date=end,
        primary_document="doc.htm",
    )


def year_fact(
    end: date, value: int, filing: Filing, *, fy: int | None = None, instant: bool = False
) -> dict[str, Any]:
    start = None if instant else (end - timedelta(days=364)).isoformat()
    return fact(
        end.isoformat(),
        value,
        start=start,
        accn=filing.accession_number,
        fy=fy if fy is not None else filing.report_date.year if filing.report_date else None,
        filed=filing.filing_date.isoformat(),
    )


def facts_of(concepts: dict[str, dict[str, list[dict[str, Any]]]]) -> CompanyFacts:
    return parse_company_facts(company_facts(CIK, "Example Corp", concepts))


# --------------------------------------------------------------------------------------------
# Fiscal years
# --------------------------------------------------------------------------------------------


def test_fiscal_years_are_counted_back_and_a_slipped_focus_is_outvoted() -> None:
    year_ends = ends()
    tenks = [tenk(e) for e in year_ends]
    rows = [
        year_fact(e, 100, f, fy=2021 if e.year == 2022 else None)  # the 2022 10-K says 2021
        for e, f in zip(year_ends, tenks, strict=True)
    ]
    labels = fiscal_labels(facts_of({"us-gaap:Revenues": {"USD": rows}}), tenks)
    assert labels == {e: e.year for e in year_ends}


def test_counting_stops_at_a_gap_between_fiscal_year_ends() -> None:
    year_ends = [date(2019, 9, 30), *ends(2)]  # no 10-K for 2021 and 2022
    tenks = [tenk(e) for e in year_ends]
    rows = [year_fact(e, 100, f) for e, f in zip(year_ends, tenks, strict=True)]
    labels = fiscal_labels(facts_of({"us-gaap:Revenues": {"USD": rows}}), tenks)
    assert labels == {date(2023, 9, 30): 2023, date(2024, 9, 30): 2024}


def test_no_fiscal_years_without_a_declared_focus() -> None:
    year_ends = ends(2)
    tenks = [tenk(e) for e in year_ends]
    rows = [year_fact(e, 100, f) | {"fy": None} for e, f in zip(year_ends, tenks, strict=True)]
    assert fiscal_labels(facts_of({"us-gaap:Revenues": {"USD": rows}}), tenks) == {}


# --------------------------------------------------------------------------------------------
# Which values become gold
# --------------------------------------------------------------------------------------------


def _company(
    concepts: dict[str, dict[str, list[dict[str, Any]]]], tenks: list[Filing]
) -> CompanyData:
    return annual_values("EXM", "Example", facts_of(concepts), tenks)


def test_a_rebuild_ignores_what_was_filed_after_the_cutoff() -> None:
    e = ends(3)
    tenks = [tenk(x) for x in e]
    rows = [year_fact(x, 100 + i, f) for i, (x, f) in enumerate(zip(e, tenks, strict=True))]
    facts = facts_of({"us-gaap:Revenues": {"USD": rows}})
    cutoff = tenks[1].filing_date
    kept = filed_by(facts, cutoff).concepts["us-gaap:Revenues"].units["USD"]
    assert [f.end for f in kept] == e[:2]  # filed on the cutoff day counts, later does not
    assert len(facts.concepts["us-gaap:Revenues"].units["USD"]) == 3


def test_a_value_every_tag_agrees_on_is_kept_with_its_fiscal_year() -> None:
    e = ends(2)
    tenks = [tenk(x) for x in e]
    revenue = [year_fact(x, 1000 + k, f) for k, (x, f) in enumerate(zip(e, tenks, strict=True))]
    c = _company({"us-gaap:Revenues": {"USD": revenue}}, tenks)
    got = c.get("revenue", 2024)
    assert got is not None
    assert (got.value, got.tag, got.end) == (Decimal(1001), "us-gaap:Revenues", e[1])
    assert c.year_ends == {2023: e[0], 2024: e[1]}


def test_tags_that_disagree_drop_the_value() -> None:
    e = ends(2)
    tenks = [tenk(x) for x in e]
    c = _company(
        {
            "us-gaap:Revenues": {
                "USD": [year_fact(x, 1000, f) for x, f in zip(e, tenks, strict=True)]
            },
            "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax": {
                "USD": [year_fact(e[1], 990, tenks[1])]
            },
        },
        tenks,
    )
    assert c.get("revenue", 2023) is not None  # only one tag reports 2023: kept
    assert c.get("revenue", 2024) is None
    assert c.dropped["tags of the metric disagree"] == 1


def test_a_restated_value_is_dropped() -> None:
    e = ends(2)
    tenks = [tenk(x) for x in e]
    rows = [
        year_fact(e[0], 100, tenks[0]),
        year_fact(e[0], 105, tenks[1], fy=2024) | {"accn": tenks[1].accession_number},  # restated
        year_fact(e[1], 120, tenks[1]),
    ]
    c = _company({"us-gaap:NetIncomeLoss": {"USD": rows}}, tenks)
    assert c.get("net_income", 2023) is None
    assert c.get("net_income", 2024) is not None
    assert c.dropped["restated or reported with two values"] == 1


def test_a_proxy_statement_is_no_restatement_and_tags_that_differ_still_drop_the_year() -> None:
    """Verizon: NetIncomeLoss is attributable net income in its 10-Ks, but its DEF 14A tags
    consolidated net income (ProfitLoss's value) as NetIncomeLoss."""
    e = ends(1)
    tenks = [tenk(e[0])]
    proxy = year_fact(e[0], 17_949, tenks[0]) | {"accn": "0000000000-25-000099", "form": "DEF 14A"}
    c = _company(
        {
            "us-gaap:NetIncomeLoss": {"USD": [year_fact(e[0], 17_506, tenks[0]), proxy]},
            "us-gaap:ProfitLoss": {"USD": [year_fact(e[0], 17_949, tenks[0])]},
        },
        tenks,
    )
    assert c.get("net_income", 2024) is None
    assert c.dropped == {"tags of the metric disagree": 1}


def test_a_restated_tag_is_never_replaced_by_another_tag() -> None:
    e = ends(2)
    tenks = [tenk(x) for x in e]
    restated = year_fact(e[0], 105, tenks[1], fy=2024) | {"accn": tenks[1].accession_number}
    c = _company(
        {
            "us-gaap:NetIncomeLoss": {"USD": [year_fact(e[0], 100, tenks[0]), restated]},
            "us-gaap:ProfitLoss": {"USD": [year_fact(e[0], 110, tenks[0])]},
        },
        tenks,
    )
    assert c.get("net_income", 2023) is None
    assert c.dropped["another tag of the metric was restated"] == 1


def test_a_tag_seen_only_in_a_later_report_still_drops_the_year() -> None:
    """A tag that reports a year only as the prior-year column of a later 10-K still counts
    (Chevron did so for cash and cash equivalents at 2021-12-31): a different value drops it."""
    e = ends(2)
    tenks = [tenk(x) for x in e]
    comparative = year_fact(e[0], 95, tenks[1], fy=2024)  # 2023's value, in the 2024 10-K
    c = _company(
        {
            "us-gaap:NetIncomeLoss": {
                "USD": [
                    year_fact(x, 100 + k, f) for k, (x, f) in enumerate(zip(e, tenks, strict=True))
                ]
            },
            "us-gaap:ProfitLoss": {"USD": [comparative, year_fact(e[1], 101, tenks[1])]},
        },
        tenks,
    )
    assert c.get("net_income", 2023) is None
    assert c.dropped == {"another tag reported another value for the period": 1}
    kept = c.get("net_income", 2024)
    assert kept is not None
    assert kept.value == Decimal(101)  # both tags agree on 2024


def test_a_metric_takes_only_tags_of_the_same_quantity() -> None:
    """Cash and cash equivalents is not cash alone, nor the total with restricted cash."""
    e = ends(1)
    tenks = [tenk(e[0])]
    c = _company(
        {
            "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {
                "USD": [year_fact(e[0], 7_285, tenks[0], instant=True)]
            },
            "us-gaap:Cash": {"USD": [year_fact(e[0], 359, tenks[0], instant=True)]},
        },
        tenks,
    )
    assert c.get("cash", 2024) is None
    assert "cash" in c.absent


def test_a_quarter_is_not_a_fiscal_year_and_metrics_never_reported_are_absent() -> None:
    e = ends(1)
    tenks = [tenk(e[0])]
    quarter = fact(
        e[0].isoformat(),
        300,
        start=(e[0] - timedelta(days=90)).isoformat(),
        accn=tenks[0].accession_number,
    )
    c = _company({"us-gaap:Revenues": {"USD": [quarter, year_fact(e[0], 999, tenks[0])]}}, tenks)
    got = c.get("revenue", 2024)
    assert got is not None
    assert got.value == Decimal(999)
    assert {"gross_profit", "cost_of_revenue", "total_assets"} <= c.absent
    assert "revenue" not in c.absent


# --------------------------------------------------------------------------------------------
# Gold math
# --------------------------------------------------------------------------------------------


def test_gold_math_is_exact() -> None:
    assert pct_change(Decimal(200), Decimal(250)) == Decimal(25)
    assert pct_change(Decimal(-200), Decimal(-100)) == Decimal(50)  # change over |base|
    assert ratio(Decimal(1), Decimal(3)) == Decimal("0.3333333333333333333333333333333333333333")
    assert share(Decimal(1), Decimal(8)) == Decimal("12.5")
    assert abs(cagr(Decimal(100), Decimal("133.1"), 3) - Decimal(10)) < Decimal("1e-30")


# --------------------------------------------------------------------------------------------
# Building the set
# --------------------------------------------------------------------------------------------


def synthetic(ticker: str, *, bank: bool = False, years: int = 4) -> CompanyData:
    """A company that reports every metric (a bank: no gross profit, no cost of revenue)."""
    year_ends = dict(zip(range(2025 - years, 2025), ends(years), strict=True))
    values: dict[tuple[str, int], Annual] = {}
    absent = {"gross_profit", "cost_of_revenue"} if bank else set()
    base = 1000 + sum(map(ord, ticker))
    for n, metric in enumerate((*FLOW, *INSTANT)):
        if metric in absent:
            continue
        for k, (fy, end) in enumerate(year_ends.items()):
            start = None if metric in INSTANT else end - timedelta(days=364)
            if metric == "eps_diluted":
                value = Decimal(f"{2 + k}.{n:02d}")
            else:
                value = Decimal((base + 37 * n) * 1_000_000 * (10 + k) // 10)
            if metric == "gross_profit":
                value = Decimal(base * 400_000)
            values[(metric, fy)] = Annual(
                metric, f"us-gaap:{metric}", UNITS[metric], fy, start, end, value, f"accn-{fy}"
            )
    return CompanyData(ticker, f"{ticker} Corp", values, year_ends, absent)


@pytest.fixture(scope="module")
def built() -> dict[Split, list[XbrlItem]]:
    tickers = [f"C{n:02d}" for n in range(18)]
    companies = {t: synthetic(t, bank=t in {"C03", "C11"}) for t in tickers}
    return build_items(companies)


def test_each_company_gets_eight_questions_in_both_languages(
    built: dict[Split, list[XbrlItem]],
) -> None:
    items = built["dev"] + built["test"]
    per_company = Counter(i.tickers[0] for i in items if i.lang == "en")
    assert set(per_company.values()) == {PER_COMPANY}
    pairs = Counter(i.question_id for i in items)
    assert set(pairs.values()) == {2}
    assert len({i.id for i in items}) == len(items)
    for qid in pairs:
        en, es = (
            next(i for i in items if i.question_id == qid and i.lang == lang)
            for lang in ("en", "es")
        )
        assert en.gold == es.gold
        assert en.question != es.question


def test_the_split_is_by_company_and_one_question_each_is_unanswerable(
    built: dict[Split, list[XbrlItem]],
) -> None:
    dev = {i.tickers[0] for i in built["dev"]}
    test = {i.tickers[0] for i in built["test"]}
    assert (len(dev), len(test)) == (15, 3)
    assert not dev & test
    for split in ("dev", "test"):
        missing = [i for i in built[split] if not i.answerable]
        assert all(i.gold is None and i.kind == "missing" and i.note for i in missing)
        assert len(missing) == 2 * len({i.tickers[0] for i in built[split]})
        assert all(i.gold is not None for i in built[split] if i.answerable)


def test_a_bank_is_asked_for_a_gross_profit_it_does_not_report(
    built: dict[Split, list[XbrlItem]],
) -> None:
    items = built["dev"] + built["test"]
    bank = next(i for i in items if i.tickers == ["C03"] and i.kind == "missing" and i.lang == "en")
    assert "gross profit" in bank.question
    other = next(
        i for i in items if i.tickers == ["C00"] and i.kind == "missing" and i.lang == "en"
    )
    assert "fiscal 2026" in other.question  # two years past the latest fiscal year


def test_a_growth_gold_is_recomputed_from_its_inputs(built: dict[Split, list[XbrlItem]]) -> None:
    gold = next(i.gold for i in built["dev"] if i.kind == "growth" and i.gold is not None)
    assert gold is not None
    a, b = gold.inputs
    assert gold.value == pct_change(a.value, b.value)
    assert (b.fy - a.fy, gold.unit) == (1, "percent")


def test_fiscal_years_in_order_are_accepted() -> None:
    assert end_dates_ok(synthetic("X"))
    bad = synthetic("X")
    bad.year_ends[2023] = bad.year_ends[2024]
    assert not end_dates_ok(bad)


def test_a_changed_test_file_breaks_the_lock(
    tmp_path: Path, built: dict[Split, list[XbrlItem]]
) -> None:
    write_items(built, tmp_path)
    assert held_out_intact(tmp_path)
    assert [i.id for i in read_items("dev", tmp_path)] == [i.id for i in built["dev"]]
    path = split_path("test", tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("2024", "2023"), encoding="utf-8")
    assert not held_out_intact(tmp_path)


# --------------------------------------------------------------------------------------------
# The committed set
# --------------------------------------------------------------------------------------------


def test_the_committed_set_is_whole_and_its_test_split_is_locked(tmp_path: Path) -> None:
    assert held_out_intact()
    assert lock_path().read_text().strip() == file_hash(split_path("test"))
    dev, test = read_items("dev"), read_items("test")
    assert (len(dev), len(test)) == (240, 400)
    assert not {t for i in dev for t in i.tickers[:1]} & {t for i in test for t in i.tickers[:1]}
    for items in (dev, test):
        assert len({i.id for i in items}) == len(items)
        assert all((i.gold is not None) == i.answerable for i in items)
        assert Counter(i.lang for i in items) == {"en": len(items) // 2, "es": len(items) // 2}
    shutil.copytree(DATA_DIR, tmp_path / "copy")
    assert held_out_intact(tmp_path / "copy")
