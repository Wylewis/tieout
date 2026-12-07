from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest

from tests.helpers import company_facts, fact
from tests.unit.xbrl_data import AAPL, WMT
from tieout.sec.models import Fact, parse_company_facts
from tieout.xbrl.periods import FiscalCalendar, PeriodKind, parse_period, quarter_ending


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


def revenues(*rows: dict[str, Any]) -> FiscalCalendar:
    return calendar(company_facts(1, "Retailer", {"us-gaap:Revenues": {"USD": list(rows)}}))


@dataclass(frozen=True)
class Filing:
    """One synthetic 10-K or 10-Q: its fy/fp say what the filing itself claims."""

    accn: str
    fy: int
    filed: str
    fp: str = "FY"

    def year(self, start: str, end: str) -> dict[str, Any]:
        return fact(end, 1, start=start, accn=self.accn, fy=self.fy, filed=self.filed)

    def quarter(self, start: str, end: str) -> dict[str, Any]:
        return fact(
            end, 1, start=start, accn=self.accn, fy=self.fy, fp=self.fp, form="10-Q",
            filed=self.filed,
        )  # fmt: skip


def end_of(cal: FiscalCalendar, fiscal_year: int, fiscal_period: str) -> date | None:
    period = cal.get(fiscal_year, fiscal_period)
    return None if period is None else period.end


def test_old_filings_are_named_the_way_the_latest_10k_names_years() -> None:
    """Walmart's 2014 filings say fy=2013 for the year Walmart calls fiscal 2014."""
    k25 = Filing("k25", 2025, "2025-03-14")
    k14 = Filing("k14", 2013, "2014-03-21")
    q13 = Filing("q13", 2013, "2013-06-07", fp="Q1")
    cal = revenues(
        k25.year("2024-02-01", "2025-01-31"),
        k25.year("2023-02-01", "2024-01-31"),
        k14.year("2013-02-01", "2014-01-31"),
        k14.year("2012-02-01", "2013-01-31"),
        q13.quarter("2013-02-01", "2013-04-30"),
        q13.quarter("2012-02-01", "2012-04-30"),
    )
    assert cal.years() == [2013, 2014, 2024, 2025]
    assert end_of(cal, 2014, "FY") == date(2014, 1, 31)
    assert end_of(cal, 2013, "FY") == date(2013, 1, 31)
    assert end_of(cal, 2014, "Q1") == date(2013, 4, 30)
    assert end_of(cal, 2013, "Q1") == date(2012, 4, 30)


def test_a_52_53_week_year_that_ends_on_january_1_keeps_its_name() -> None:
    k23 = Filing("k23", 2023, "2024-02-16")
    k22 = Filing("k22", 2022, "2023-02-16")
    cal = revenues(
        k23.year("2023-01-02", "2023-12-31"),
        k23.year("2022-01-03", "2023-01-01"),
        k22.year("2022-01-03", "2023-01-01"),
        k22.year("2021-01-04", "2022-01-02"),
    )
    assert end_of(cal, 2023, "FY") == date(2023, 12, 31)
    assert end_of(cal, 2022, "FY") == date(2023, 1, 1)
    assert end_of(cal, 2021, "FY") == date(2022, 1, 2)


def test_quarters_are_placed_by_their_dates_not_by_the_filings_fp() -> None:
    """NVIDIA's 10-Q for the quarter that ended 2010-05-02 says fp=Q2; it is Q1 of FY2011."""
    q10 = Filing("q10", 2010, "2010-05-21", fp="Q2")
    cal = revenues(
        Filing("k11", 2011, "2011-03-16").year("2010-02-01", "2011-01-30"),
        q10.quarter("2010-02-01", "2010-05-02"),
        q10.quarter("2009-01-26", "2009-04-26"),
    )
    assert end_of(cal, 2011, "Q1") == date(2010, 5, 2)
    assert end_of(cal, 2010, "Q1") == date(2009, 4, 26)  # no 10-K for FY2010: from the anchor
    assert cal.get(2011, "Q2") is None


def test_a_period_that_had_not_ended_when_filed_is_not_a_reported_quarter() -> None:
    q2 = Filing("q2", 2014, "2013-08-21", fp="Q2")
    cal = revenues(
        Filing("k13", 2013, "2013-03-12").year("2012-01-30", "2013-01-27"),
        q2.quarter("2013-04-29", "2013-07-28"),
        q2.quarter("2013-07-29", "2013-10-27"),  # an outlook for the next quarter
    )
    assert end_of(cal, 2014, "Q2") == date(2013, 7, 28)
    assert cal.get(2014, "Q3") is None


def test_before_the_first_10k_the_latest_10q_anchors_the_calendar() -> None:
    q2 = Filing("q2", 2025, "2025-08-10", fp="Q2")
    cal = revenues(q2.quarter("2025-04-01", "2025-06-30"), q2.quarter("2024-04-01", "2024-06-30"))
    assert cal.years() == []
    assert end_of(cal, 2025, "Q2") == date(2025, 6, 30)
    assert end_of(cal, 2024, "Q2") == date(2024, 6, 30)


@pytest.mark.parametrize(
    ("end", "expected"),
    [
        (date(2023, 12, 30), (2024, 1)),
        (date(2024, 3, 30), (2024, 2)),
        (date(2024, 6, 29), (2024, 3)),
        (date(2024, 12, 28), (2025, 1)),  # after the anchor: the year in progress
        (date(2024, 9, 28), None),  # a fiscal year end: Q4 comes from the 10-K
        (date(2024, 8, 15), None),  # not a fiscal quarter end
    ],
)
def test_quarter_ending(end: date, expected: tuple[int, int] | None) -> None:
    assert quarter_ending(end, (2024, date(2024, 9, 28))) == expected
