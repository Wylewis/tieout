from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.verify.quantity import Lang, QuantityError, parse_quantity, read_number

O_ACUTE = "\N{LATIN SMALL LETTER O WITH ACUTE}"  # dólares, acción
A_ACUTE = "\N{LATIN SMALL LETTER A WITH ACUTE}"  # más


@pytest.mark.parametrize(
    ("text", "lang", "value", "half_unit", "unit"),
    [
        # English
        ("$391.0 billion", "en", "391000000000", "50000000", "USD"),
        ("$391,035 million", "en", "391035000000", "500000", "USD"),
        ("$391.035 billion", "en", "391035000000", "500000", "USD"),
        ("$391.0B", "en", "391000000000", "50000000", "USD"),
        ("US$391bn", "en", "391000000000", "500000000", "USD"),
        ("$391k", "en", "391000", "500", "USD"),
        ("$1.2 trillion", "en", "1200000000000", "50000000000", "USD"),
        ("391,035 million dollars", "en", "391035000000", "500000", "USD"),
        ("$391 billion USD", "en", "391000000000", "500000000", "USD"),
        ("(1,234)", "en", "-1234", "0.5", "number"),
        ("$(1,234)", "en", "-1234", "0.5", "USD"),
        ("($1.2 billion)", "en", "-1200000000", "50000000", "USD"),
        ("-$1.2 billion", "en", "-1200000000", "50000000", "USD"),
        ("\N{MINUS SIGN}2.0%", "en", "-2.0", "0.05", "percent"),
        ("+2.0%", "en", "2.0", "0.05", "percent"),
        ("12.5%", "en", "12.5", "0.05", "percent"),
        ("12.5 percent", "en", "12.5", "0.05", "percent"),
        ("50 bps", "en", "0.50", "0.005", "percent"),
        ("$6.08 per share", "en", "6.08", "0.005", "USD/shares"),
        ("$6.08 per diluted share", "en", "6.08", "0.005", "USD/shares"),
        ("$6.08", "en", "6.08", "0.005", "USD"),
        ("15.1 billion shares", "en", "15100000000", "50000000", "shares"),
        ("2.5x", "en", "2.5", "0.05", "number"),
        ("\N{EURO SIGN}5 million", "en", "5000000", "500000", "EUR"),
        ("1,234", "en", "1234", "0.5", "number"),
        ("1.234", "en", "1.234", "0.0005", "number"),
        ("1,234,567.89", "en", "1234567.89", "0.005", "number"),
        ("$391.0 billion.", "en", "391000000000", "50000000", "USD"),  # sentence punctuation
        # Spanish
        (f"391.035 millones de d{O_ACUTE}lares", "es", "391035000000", "500000", "USD"),
        ("391,0 mil millones", "es", "391000000000", "50000000", "number"),
        ("391,0 miles de millones de dolares", "es", "391000000000", "50000000", "USD"),
        ("US$ 391.035 millones", "es", "391035000000", "500000", "USD"),
        (f"1,2 billones de d{O_ACUTE}lares", "es", "1200000000000", "50000000000", "USD"),  # 10^12
        (f"6,08 d{O_ACUTE}lares por acci{O_ACUTE}n", "es", "6.08", "0.005", "USD/shares"),
        ("2,0 %", "es", "2.0", "0.05", "percent"),
        ("2,0 por ciento", "es", "2.0", "0.05", "percent"),
        ("(1.234)", "es", "-1234", "0.5", "number"),
        ("1.234", "es", "1234", "0.5", "number"),
        ("1,234", "es", "1.234", "0.0005", "number"),
        ("0,125", "es", "0.125", "0.0005", "number"),
        ("1 234,5", "es", "1234.5", "0.05", "number"),
        ("1.234.567,89", "es", "1234567.89", "0.005", "number"),
        ("391 mdd", "es", "391000000", "500000", "USD"),
        ("391 mil", "es", "391000", "500", "number"),
    ],
)  # fmt: skip
def test_reads_figures(text: str, lang: Lang, value: str, half_unit: str, unit: str) -> None:
    q = parse_quantity(text, lang)
    assert (q.value, q.half_unit, q.unit) == (Decimal(value), Decimal(half_unit), unit)


def test_the_last_digit_shown_sets_the_precision() -> None:
    assert parse_quantity("$391 billion").half_unit == Decimal(500_000_000)
    assert parse_quantity("$391.0 billion").half_unit == Decimal(50_000_000)
    assert parse_quantity("$391.04 billion").half_unit == Decimal(5_000_000)
    assert parse_quantity("$391,035,000,000").half_unit == Decimal("0.5")


def test_hedges_are_read_and_keep_the_rule() -> None:
    q = parse_quantity("about $391 billion")
    assert q.approximate
    assert q.half_unit == Decimal(500_000_000)
    assert parse_quantity("aproximadamente 391 mil millones de dolares", "es").approximate


def test_agrees_with_is_inclusive_at_the_half_unit() -> None:
    q = parse_quantity("$391.04 billion")  # 391.035 rounds either way: both readings agree
    assert q.agrees_with(Decimal(391_035_000_000))
    assert q.agrees_with(Decimal(391_045_000_000))
    assert not q.agrees_with(Decimal(391_034_999_999))


@pytest.mark.parametrize(
    ("text", "lang", "message"),
    [
        ("", "en", "no number"),
        ("billion", "en", "no number"),
        ("more than $1 billion", "en", "states a bound"),
        ("over 12%", "en", "states a bound"),
        (f"m{A_ACUTE}s de 391 millones", "es", "states a bound"),
        ("391 M", "es", "ambiguous in Spanish"),
        ("$1-2 billion", "en", "more than one number"),
        ("Q2 2024 revenue", "en", "not a well-formed number"),
        ("revenue of $391 billion", "en", "cannot read"),
        ("12,34,567", "en", "not a well-formed number"),
        ("1,2.3", "en", "not a well-formed number"),
        ("$5%", "en", "both a percentage and an amount"),
        ("$5 shares", "en", "both a share count and an amount"),
        ("\N{EURO SIGN}6.08 per share", "en", "USD only"),
        ("$391 \N{EURO SIGN}", "en", "more than one currency"),
        ("(391", "en", "unbalanced parentheses"),
        ("-(391)", "en", "conflicting signs"),
        ("391 million billion", "en", "more than one scale word"),
        ("391 mdd millones", "es", "more than one scale word"),
    ],
)
def test_refuses_to_guess(text: str, lang: Lang, message: str) -> None:
    with pytest.raises(QuantityError, match=message):
        parse_quantity(text, lang)


def test_errors_carry_a_hint() -> None:
    with pytest.raises(QuantityError) as err:
        parse_quantity("revenue of $391 billion")
    assert "as written" in err.value.hints[0]


@given(st.integers(min_value=0, max_value=10**15), st.integers(min_value=0, max_value=4))
def test_formatting_round_trips(units: int, places: int) -> None:
    """Any number printed with English or Spanish separators reads back exactly."""
    number = Decimal(units).scaleb(-places)
    english = f"{number:,.{places}f}"
    spanish = english.translate(str.maketrans(",.", ".,"))
    # A lone group of three after the only separator is ambiguous by design: the language decides.
    assert read_number(english, "en") == number
    assert read_number(spanish, "es") == number
