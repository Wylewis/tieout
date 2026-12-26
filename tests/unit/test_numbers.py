from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.filings.numbers import declared_scale, detect_scale, parse_number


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
        ("-2%", Decimal(-2)),  # Nike prints its decreases this way
        ("\N{MINUS SIGN}1,234", Decimal(-1234)),
        ("-$45.5", Decimal("-45.5")),
        ("1\N{NO-BREAK SPACE}%", Decimal(1)),
    ],
)
def test_parse_number(text: str, expected: Decimal) -> None:
    assert parse_number(text) == expected


@pytest.mark.parametrize(
    "text", ["", "   ", "abc", "1,23", "12a", "2024-09-28", "1.2.3", "$", "5-7", "-x"]
)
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
        ("(millions, except footnotes)", Decimal(1_000_000)),
        ("($ in thousands)", Decimal(1_000)),
        ("Millions of dollars", Decimal(1_000_000)),
        ("Total net sales", None),
        ("At December 31 Millions of dollars", None),  # a units cell is read cell by cell
        ("we invested billions of dollars", None),
    ],
)
def test_detect_scale(text: str, expected: Decimal | None) -> None:
    assert detect_scale(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Millions of dollars, except per-share amounts", Decimal(1_000_000)),
        ("(In thousands, except per share data)", Decimal(1_000)),
        ("(Dollars in millions)", Decimal(1_000_000)),
        (
            "Basis. All amounts are presented in millions of dollars, unless otherwise "
            "specified. Certain amounts were reclassified.",
            Decimal(1_000_000),
        ),
        ("Millions of customers use our products", None),
        ("Revenue was $5 million in 2024.", None),
        ("The table below is in millions.", None),  # states the units of one table only
    ],
)
def test_declared_scale(text: str, expected: Decimal | None) -> None:
    assert declared_scale(text) == expected
