from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.calc.engine import MAX_EXPRESSION_CHARS, CalcError, calculate


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("0.1 + 0.2", "0.3"),  # exact: no binary floats anywhere
        ("6.08", "6.08"),
        ("1e3 * 2", "2000"),
        ("1_000 + 1", "1001"),
        ("-(2) ** 2", "-4"),  # Python precedence: -(2 ** 2)
        ("2 ** -2", "0.25"),
        ("10 / 4", "2.5"),
        ("round(2.675, 2)", "2.68"),  # half up, unlike float round()
        ("round(1234.5)", "1235"),
        ("round(1234567, -3)", "1.235E+6"),
        ("abs(-3) + min(4, 2, 9) + max(1, 5)", "10"),
        ("sum(1, 2, 3) / avg(1, 2, 3)", "3"),
        ("pct_change(383285000000, 391035000000)", "2.021994077514121345734897008753278"),
        ("pct_change(-50, -25)", "50"),  # divides by |old|: a smaller loss is an increase
        ("cagr(100, 121, 2)", "10.00000000000000000000000000000000"),
    ],
)
def test_values(expression: str, expected: str) -> None:
    assert calculate(expression).value == Decimal(expected)


def test_variables_and_steps() -> None:
    result = calculate(
        "(rev24 - rev23) / rev23 * 100", {"rev24": 391035000000, "rev23": "383285000000"}
    )
    assert result.variables == {"rev24": Decimal(391035000000), "rev23": Decimal(383285000000)}
    assert [s.operation for s in result.steps] == [
        "391035000000 - 383285000000",
        "7750000000 / 383285000000",
        "0.02021994077514121345734897008753278 * 100",
    ]
    assert result.steps[-1].result == result.value


def test_long_sums_are_fine() -> None:
    result = calculate(" + ".join(["1"] * 99))
    assert result.value == 99
    assert len(result.steps) == 98


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ('__import__("os").system("id")', "only these functions"),
        ("open('/etc/passwd')", "only these functions"),
        ("(1).real", "Attribute is not allowed"),
        ("().__class__.__bases__", "Attribute is not allowed"),
        ("a[0]", "Subscript is not allowed"),
        ("lambda: 1", "Lambda is not allowed"),
        ("[x for x in (1, 2)]", "ListComp is not allowed"),
        ("1 if 1 else 2", "IfExp is not allowed"),
        ("1 < 2", "Compare is not allowed"),
        ("x := 1", "not a valid expression"),
        ("'a' * 3", "not a number"),
        ("True + 1", "not a number"),
        ("1j", "not a number"),
        ("0x10", "not a decimal number"),
        ("1,234,567", "a comma outside a function call"),
        ("12.5%", "not a valid expression"),
        ("12.5 % 3", "unsupported operator"),
        ("7 // 2", "unsupported operator"),
        ("2 ** 1000", "exponent 1000 is larger than 100"),
        ("9 ** 99 ** 2", "exponent 9801 is larger than 100"),
        ("1e999 * 10", "result too large"),
        ("1 / 0", "division by zero"),
        ("(-8) ** 0.5", "invalid operation"),
        ("abs(x=1)", "positional arguments only"),
        ("max()", "max() takes 1 or more arguments, got 0"),
        ("round(1.5, 0.5)", "places must be a whole number"),
        ("pct_change(0, 5)", "old value is zero"),
        ("cagr(-1, 5, 2)", "must all be positive"),
        ("x + 1", "unknown variable 'x'"),
        ("", "empty expression"),
        ("1 +" + " 1 +" * 400 + " 1", "expression longer than"),
        ("-" * 120 + "1", "too large or too deeply nested"),
        (" + ".join(["1"] * 200), "too large or too deeply nested"),
    ],
)
def test_rejects(expression: str, message: str) -> None:
    with pytest.raises(CalcError, match=message.replace("(", r"\(").replace(")", r"\)")):
        calculate(expression)


def test_rejects_bad_variables() -> None:
    with pytest.raises(CalcError, match="invalid variable name"):
        calculate("1", {"__class__x;": 1})
    with pytest.raises(CalcError, match="invalid variable name 'max'"):
        calculate("1", {"max": 1})
    with pytest.raises(CalcError, match="is not a number"):
        calculate("a", {"a": "1,234"})
    with pytest.raises(CalcError, match="finite"):
        calculate("a", {"a": "NaN"})


def test_hints_are_actionable() -> None:
    with pytest.raises(CalcError) as err:
        calculate("x", {"a": 1, "b": 2})
    assert err.value.hints == ["Variables: a, b."]
    assert len("1 +" * 400) > MAX_EXPRESSION_CHARS


# Property: on random expression trees the calculator agrees with exact rational arithmetic,
# within the rounding error its 34 significant digits allow. That error is tracked per node:
# a relative bound alone fails on cancellation (a - b with a ~ b keeps the absolute error of
# a and b, which is large next to a small result).

_LITERALS = st.decimals(
    min_value=Decimal(-(10**12)), max_value=Decimal(10**12), places=4, allow_nan=False
)
_ULP = Fraction(1, 10**33)  # one rounding at 34 significant digits moves x by under |x| * 1e-33


@st.composite
def _expression(draw: st.DrawFn, depth: int = 0) -> tuple[str, Fraction, Fraction]:
    """(source, exact value, bound on |computed - exact|)."""
    if depth >= 4 or draw(st.booleans()):
        d = draw(_LITERALS)
        text = format(d, "f")
        return (f"({text})" if d < 0 else text), Fraction(text), Fraction(0)  # read exactly
    left_text, left, el = draw(_expression(depth + 1))
    right_text, right, er = draw(_expression(depth + 1))
    op = draw(st.sampled_from(["+", "-", "*", "/"]))
    if op == "/" and abs(right) <= er:
        op = "+"  # the computed divisor could be zero
    if op == "+":
        value, err = left + right, el + er
    elif op == "-":
        value, err = left - right, el + er
    elif op == "*":
        value, err = left * right, abs(left) * er + abs(right) * el + el * er
    else:
        value = left / right
        err = (el * abs(right) + abs(left) * er) / (abs(right) * (abs(right) - er))
    return f"({left_text} {op} {right_text})", value, err + (abs(value) + err) * _ULP


@given(_expression())
def test_agrees_with_fractions(case: tuple[str, Fraction, Fraction]) -> None:
    text, exact, bound = case
    assert abs(Fraction(calculate(text).value) - exact) <= bound


def test_cancellation_keeps_the_absolute_error_of_its_operands() -> None:
    """Found by Hypothesis: 34 digits of -1000000000.0000666... leave ~1e-24 of absolute
    error, which survives the subtraction that brings the result down to 3.33."""
    text = "(-999999996.6668) - ((0.0001 / (-0.0006)) + (-999999999.8334))"
    error = abs(Fraction(calculate(text).value) - Fraction(49999, 15000))
    assert 0 < error < Fraction(1, 10**23)


@given(
    st.integers(min_value=-(10**15), max_value=10**15),
    st.integers(min_value=-(10**15), max_value=10**15),
)
def test_integer_arithmetic_is_exact(a: int, b: int) -> None:
    assert calculate("a + b - a * b", {"a": a, "b": b}).value == a + b - a * b
