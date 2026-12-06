from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.filings.numbers import detect_scale, parse_number


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,234", Decimal(1234)),
        ("$1,234.50", Decimal("1234.50")),
        ("$ 391,035", Decimal(391035)),
        ("(1,234)", Decimal(-1234)),
        ("$(1,234.5)", Decimal("-1234.5")),
        ("( 12 )", Decimal(-12)),
        ("12.5%", Decimal("12.5")),
        ("(3.2)%", Decimal("-3.2")),
        (".5", Decimal("0.5")),
        ("\N{EURO SIGN}7", Decimal(7)),
        ("\N{EM DASH}", Decimal(0)),
        ("-", Decimal(0)),
        ("1\N{NO-BREAK SPACE}%", Decimal(1)),
    ],
)
def test_parse_number(text: str, expected: Decimal) -> None:
    assert parse_number(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "abc", "1,23", "12a", "2024-09-28", "1.2.3", "$"])
def test_parse_number_rejects(text: str) -> None:
    assert parse_number(text) is None


@given(st.integers(min_value=0, max_value=10**15), st.booleans(), st.booleans())
def test_parse_number_round_trips_statement_formatting(
    n: int, negative: bool, dollar: bool
) -> None:
    text = f"{n:,}"
    if dollar:
        text = "$" + text
    if negative:
        text = f"({text})"
    assert parse_number(text) == (-n if negative else n)


@given(st.decimals(min_value=0, max_value=10**9, places=2, allow_nan=False))
def test_parse_number_decimals(value: Decimal) -> None:
    assert parse_number(f"{value:,.2f}") == value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(In millions, except per-share amounts)", Decimal(1_000_000)),
        ("Dollars in thousands", Decimal(1_000)),
        ("in Billions", Decimal(10**9)),
        ("Total net sales", None),
    ],
)
def test_detect_scale(text: str, expected: Decimal | None) -> None:
    assert detect_scale(text) == expected
