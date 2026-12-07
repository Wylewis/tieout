from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from tests.unit.xbrl_data import AAPL, WMT
from tieout.sec.models import Fact, parse_company_facts
from tieout.xbrl.periods import FiscalCalendar, PeriodKind, parse_period


@pytest.mark.parametrize(
    ("text", "kind", "fy", "quarter"),
    [
        ("FY2024", PeriodKind.FISCAL_YEAR, 2024, None),
        ("fy24", PeriodKind.FISCAL_YEAR, 2024, None),
        ("fiscal 2024", PeriodKind.FISCAL_YEAR, 2024, None),
        ("Fiscal Year 2024", PeriodKind.FISCAL_YEAR, 2024, None),
        ("2024", PeriodKind.FISCAL_YEAR, 2024, None),
        ("Q2 2024", PeriodKind.FISCAL_QUARTER, 2024, 2),
        ("q3 fy2025", PeriodKind.FISCAL_QUARTER, 2025, 3),
        ("2024Q1", PeriodKind.FISCAL_QUARTER, 2024, 1),
        ("FY2024 Q4", PeriodKind.FISCAL_QUARTER, 2024, 4),
    ],
)
def test_parse_fiscal_periods(text: str, kind: PeriodKind, fy: int, quarter: int | None) -> None:
    q = parse_period(text)
    assert (q.kind, q.fiscal_year, q.quarter) == (kind, fy, quarter)


def test_parse_dates() -> None:
    instant = parse_period("as of 2024-09-28")
    assert instant.kind is PeriodKind.INSTANT
    assert instant.end == date(2024, 9, 28)
    rng = parse_period("2023-10-01..2024-09-28")
    assert (rng.kind, rng.start, rng.end) == (
        PeriodKind.RANGE,
        date(2023, 10, 1),
        date(2024, 9, 28),
    )
    assert parse_period("2023-10-01 to 2024-09-28").kind is PeriodKind.RANGE
    assert parse_period("FY2024").describe() == "FY2024"
    assert parse_period("Q1 2025").describe() == "Q1 FY2025"


@pytest.mark.parametrize(
    "bad", ["", "last year", "Q5 2024", "2024-13-01", "2024-09-28..2024-01-01"]
)
def test_rejects_unclear_periods(bad: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - message varies by failure
        parse_period(bad)


def calendar(raw: Any) -> FiscalCalendar:
    return FiscalCalendar.from_facts(parse_company_facts(raw))


def test_calendar_uses_the_filings_own_current_period() -> None:
    cal = calendar(AAPL)
    fy24 = cal.get(2024, "FY")
    assert fy24 is not None
    assert (fy24.start, fy24.end) == (date(2023, 10, 1), date(2024, 9, 28))
    q1 = cal.get(2025, "Q1")
    assert q1 is not None
    assert q1.end == date(2024, 12, 28)
    # FY2022 has no 10-K of its own here: it is inferred from the comparatives in later 10-Ks.
    assert cal.years() == [2017, 2022, 2023, 2024]
    fy22 = cal.get(2022, "FY")
    assert fy22 is not None
    assert fy22.end == date(2022, 9, 24)
    # A direct definition always wins over an inferred one.
    fy23 = cal.get(2023, "FY")
    assert fy23 is not None
    assert fy23.form == "10-K"
    assert fy23.end == date(2023, 9, 30)


def test_fiscal_year_named_by_end_year() -> None:
    fy25 = calendar(WMT).get(2025, "FY")
    assert fy25 is not None
    assert fy25.end == date(2025, 1, 31)


def test_labels_facts_by_dates_not_by_filing_fy() -> None:
    cal = calendar(AAPL)
    fy23_value_in_fy24_filing = Fact.model_validate(
        {"start": "2022-09-25", "end": "2023-09-30", "val": 1, "accn": "x", "fy": 2024,
         "fp": "FY", "form": "10-K", "filed": "2024-11-01"}
    )  # fmt: skip
    assert cal.label(fy23_value_in_fy24_filing) == (2023, "FY")
    q4 = Fact.model_validate(
        {"start": "2024-06-30", "end": "2024-09-28", "val": 1, "accn": "x", "form": "10-K",
         "filed": "2024-11-01"}
    )  # fmt: skip
    assert cal.label(q4) == (2024, "Q4")
    unknown = Fact.model_validate(
        {"end": "2020-01-01", "val": 1, "accn": "x", "form": "10-K", "filed": "2020-02-01"}
    )
    assert cal.label(unknown) is None


def test_calendar_is_built_once_per_facts_object() -> None:
    facts = parse_company_facts(AAPL)
    assert FiscalCalendar.of(facts) is FiscalCalendar.of(facts)
    assert FiscalCalendar.of(parse_company_facts(AAPL)) is not FiscalCalendar.of(facts)
