"""Read a figure the way people write it, in English or Spanish, with the precision it states.

"$391.0 billion" is 391,000,000,000 USD stated to the nearest 0.1 billion, so it agrees with
any reported value within 50,000,000 of it. That half unit of the last digit shown is the only
tolerance a tie-out uses. A loose percentage would let wrong figures through.

Spanish differs in ways that matter here:
- separators are swapped: "1.234,5" is 1234.5;
- "billón" is 10^12 and "mil millones" is 10^9 (an English "billion");
- "M" can mean miles or millones, so it is refused rather than guessed.

A lone separator followed by exactly three digits ("1,234" or "1.234") is the one ambiguous
shape: the claim's language decides. Bounds ("more than $1 billion") and ranges are refused
too: they are not figures, and reading them as one would turn a true bound into a mismatch.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from tieout.errors import TieOutError

Lang = Literal["en", "es"]
Unit = Literal["USD", "EUR", "GBP", "USD/shares", "shares", "percent", "number"]

_FORMATS_HINT = (
    "Pass the figure alone, as written: '$391.0 billion', '$391,035 million', '(1,234)', "
    "'12.5%', '$6.08 per share', '391.035 millones de dolares', '391,0 mil millones'."
)


class QuantityError(TieOutError):
    """The text is not a single figure we can read without guessing. The message says why."""

    def __init__(self, message: str, *, hints: list[str] | None = None) -> None:
        super().__init__(message)
        self.hints = hints if hints is not None else [_FORMATS_HINT]


class Quantity(BaseModel):
    text: str
    value: Decimal  # in base units: dollars, shares, percentage points
    half_unit: Decimal  # half a unit of the last digit shown, in base units
    unit: Unit
    approximate: bool = False  # "about", "approximately": the precision rule still applies

    def agrees_with(self, reported: Decimal) -> bool:
        """Is `reported` what this figure says, at the precision it is stated?"""
        return abs(self.value - reported) <= self.half_unit


# ---------------------------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------------------------

_NUMBER_RE = re.compile(
    r"\d(?:[\d.,\N{NO-BREAK SPACE}\N{NARROW NO-BREAK SPACE}\N{THIN SPACE} ]*\d)?"
)
_SPACES = str.maketrans(
    {"\N{NO-BREAK SPACE}": " ", "\N{NARROW NO-BREAK SPACE}": " ", "\N{THIN SPACE}": " "}
)


def _grouped(int_part: str, sep: str) -> bool:
    return re.fullmatch(rf"\d{{1,3}}(?:{re.escape(sep)}\d{{3}})+", int_part) is not None


def _decimal_separator(t: str, lang: Lang) -> str | None:
    """Which of '.' and ',' marks decimals in `t` (None: only thousands separators)."""
    seps = [s for s in ".," if s in t]
    if len(seps) == 2:  # both present: the last one is the decimal separator
        return "." if t.rfind(".") > t.rfind(",") else ","
    sep = seps[0]
    int_part, _, frac = t.rpartition(sep)
    if t.count(sep) > 1:
        return None  # "1,234,567"
    if len(frac) == 3 and int_part != "0":
        # "1,234" or "1.234": English reads "," as thousands, Spanish reads "." as thousands.
        return sep if (sep == ".") == (lang == "en") else None
    return sep


def read_number(token: str, lang: Lang) -> Decimal:
    """'1,234.5' / '1.234,5' / '1 234,5' → Decimal('1234.5'), keeping the digits shown."""
    t = token.translate(_SPACES)
    bad = QuantityError(f"{token!r} is not a well-formed number")
    if " " in t:
        m = re.fullmatch(r"(\d{1,3}(?: \d{3})+)(?:[.,](\d+))?", t)
        if not m:
            raise bad
        whole, frac = m.group(1).replace(" ", ""), m.group(2)
        return Decimal(f"{whole}.{frac}" if frac else whole)
    if "." not in t and "," not in t:
        return Decimal(t)

    decimal_sep = _decimal_separator(t, lang)
    if decimal_sep is None:
        thousands_sep = "," if "," in t else "."
    else:
        thousands_sep = "," if decimal_sep == "." else "."
    int_part, frac = t, ""
    if decimal_sep is not None:
        int_part, _, frac = t.rpartition(decimal_sep)
        if not frac.isdigit():
            raise bad
    if thousands_sep in int_part and not _grouped(int_part, thousands_sep):
        raise bad
    digits = int_part.replace(thousands_sep, "")
    if not digits.isdigit():
        raise bad
    return Decimal(f"{digits}.{frac}" if frac else digits)


# ---------------------------------------------------------------------------------------------
# Words around the number
# ---------------------------------------------------------------------------------------------

SCALE_WORDS: dict[str, int] = {
    "thousand": 3, "thousands": 3, "k": 3, "mil": 3, "miles": 3,
    "million": 6, "millions": 6, "mn": 6, "mln": 6, "mm": 6, "m": 6, "millon": 6, "millones": 6,
    "billion": 9, "billions": 9, "bn": 9, "bln": 9, "b": 9,
    "mil millones": 9, "miles de millones": 9, "millardo": 9, "millardos": 9,
    "trillion": 12, "trillions": 12, "tn": 12, "t": 12, "billon": 12, "billones": 12,
}  # fmt: skip
_SCALE_ALT = "|".join(re.escape(w) for w in sorted(SCALE_WORDS, key=len, reverse=True))


def _alternation(parts: list[tuple[str, str]]) -> re.Pattern[str]:
    return re.compile("|".join(f"(?P<{kind}>{pattern})" for kind, pattern in parts))


_W = r"(?![a-z])"  # a word ends here (accents are folded away before matching)
_PREFIX = _alternation(
    [
        (
            "bound",
            rf"(?:more than|less than|fewer than|at least|at most|up to|over|above|under|below"
            rf"|nearly|almost|mas de|menos de|al menos|hasta|casi){_W}|>=?|<=?"
            r"|\N{GREATER-THAN OR EQUAL TO}|\N{LESS-THAN OR EQUAL TO}",
        ),
        (
            "hedge",
            rf"(?:about|approximately|approx\.?|roughly|around|some|aproximadamente"
            rf"|alrededor de|cerca de|unos|unas){_W}|~|\N{{ALMOST EQUAL TO}}",
        ),
        ("minus", r"[-\N{MINUS SIGN}\N{EN DASH}]"),  # hyphen, minus sign, en dash
        ("plus", r"\+"),
        ("open", r"\("),
        ("usd", rf"us\$|u\.s\.\s?\$|\$|usd{_W}"),
        ("eur", rf"\N{{EURO SIGN}}|eur{_W}"),
        ("gbp", rf"\N{{POUND SIGN}}|gbp{_W}"),
    ]
)
_SUFFIX = _alternation(
    [
        (
            "percent",
            rf"%|(?:percent|per cent|pct|por ciento|percentage points?|puntos? porcentuales?"
            rf"|pp){_W}|p\.p\.?",
        ),
        ("bps", rf"(?:bps|basis points?|puntos? basicos|pb){_W}"),
        (
            "per_share",
            rf"(?:per (?:diluted |basic )?share|a share|por accion(?: diluida| basica)?){_W}"
            r"|/\s?share",
        ),
        ("shares", rf"(?:shares|share|acciones|accion){_W}"),
        ("times", rf"(?:x|times|veces){_W}"),
        ("usd_scaled", rf"(?:mmdd|mdd){_W}"),  # Mexican usage: (miles de) millones de dólares
        ("scale", rf"(?:{_SCALE_ALT}){_W}"),
        (
            "usd",
            rf"us\$|u\.s\.\s?\$|\$|(?:usd|u\.s\. dollars?|us dollars?|dollars?"
            rf"|dolares?(?: estadounidenses)?){_W}",
        ),
        ("eur", rf"\N{{EURO SIGN}}|(?:eur|euros?){_W}"),
        ("gbp", rf"\N{{POUND SIGN}}|(?:gbp|pounds?|libras?){_W}"),
        ("close", r"\)"),
        ("of", rf"de{_W}"),  # "391 millones de dólares"
    ]
)


_CURRENCY: dict[str, Unit] = {"usd": "USD", "usd_scaled": "USD", "eur": "EUR", "gbp": "GBP"}


def _fold(text: str) -> str:
    """Lower case, accents removed, spaces collapsed: 'Millón' → 'millon'."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.lower().split())


def _tokens(text: str, pattern: re.Pattern[str], original: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    rest = text.strip()
    while rest:
        m = pattern.match(rest)
        if not m or not m.lastgroup:
            raise QuantityError(f"cannot read {rest!r} in {original!r}")
        out.append((m.lastgroup, m.group(0)))
        rest = rest[m.end() :].strip()
    return out


def _plain(d: Decimal) -> Decimal:
    """3.91035E+11 → 391035000000: same value, printed without an exponent."""
    return Decimal(format(d, "f"))


def half_unit_of(number: Decimal, scale_exponent: int = 0) -> Decimal:
    """Half a unit of the last digit `number` shows, times 10**scale_exponent: 391.0 → 0.05."""
    digits_exponent = number.as_tuple().exponent
    if not isinstance(digits_exponent, int):
        raise QuantityError(f"{number} is not a finite number")
    return _plain(Decimal(5).scaleb(digits_exponent - 1 + scale_exponent))


def _negative(kinds: list[str], text: str) -> bool:
    if kinds.count("open") != kinds.count("close") or kinds.count("open") > 1:
        raise QuantityError(f"unbalanced parentheses in {text!r}")
    negative = "open" in kinds or "minus" in kinds
    if kinds.count("minus") + kinds.count("open") > 1 or (negative and "plus" in kinds):
        raise QuantityError(f"conflicting signs in {text!r}")
    return negative


def _exponent(suffix: list[tuple[str, str]], lang: Lang, text: str) -> int:
    """Power of ten the scale words apply: 'billion' 9, 'mil millones' 9, 'bps' -2."""
    exponents: list[int] = []
    for kind, word in suffix:
        if kind == "scale":
            if word == "m" and lang == "es":
                raise QuantityError(
                    f"'M' is ambiguous in Spanish (miles or millones) in {text!r}",
                    hints=["Write the word: '391 mil' or '391 millones'."],
                )
            exponents.append(SCALE_WORDS[word])
        elif kind == "usd_scaled":
            exponents.append(9 if word == "mmdd" else 6)
    if len(exponents) > 1:
        raise QuantityError(f"more than one scale word in {text!r}")
    basis_points = any(kind == "bps" for kind, _ in suffix)
    return (exponents[0] if exponents else 0) - (2 if basis_points else 0)


def _unit(kinds: list[str], text: str) -> Unit:
    currencies = {_CURRENCY[k] for k in kinds if k in _CURRENCY}
    if len(currencies) > 1:
        raise QuantityError(f"more than one currency in {text!r}")
    currency = next(iter(currencies), None)
    if "percent" in kinds or "bps" in kinds:
        if currency:
            raise QuantityError(f"{text!r} is both a percentage and an amount")
        return "percent"
    if "per_share" in kinds:
        if currency not in {None, "USD"}:
            raise QuantityError(f"per-share amounts are read in USD only, not {currency}")
        return "USD/shares"
    if "shares" in kinds:
        if currency:
            raise QuantityError(f"{text!r} is both a share count and an amount")
        return "shares"
    return currency or "number"


def parse_quantity(text: str, lang: Lang = "en") -> Quantity:
    """Read one figure. Raises QuantityError rather than guess."""
    numbers = list(_NUMBER_RE.finditer(text))
    if not numbers:
        raise QuantityError(f"no number in {text!r}")
    if len(numbers) > 1:
        shown = ", ".join(repr(m.group(0)) for m in numbers)
        raise QuantityError(f"more than one number in {text!r} ({shown}): pass one figure")
    m = numbers[0]
    number = read_number(m.group(0), lang)
    prefix = _tokens(_fold(text[: m.start()]), _PREFIX, text)
    suffix = _tokens(_fold(text[m.end() :]).rstrip(".,;:"), _SUFFIX, text)
    kinds = [k for k, _ in prefix + suffix]
    if "bound" in kinds:
        raise QuantityError(
            f"{text!r} states a bound, not a figure",
            hints=["Tie out the figure itself ('$391.0 billion'), not a bound around it."],
        )

    exponent = _exponent(suffix, lang, text)
    value = -number if _negative(kinds, text) else number
    return Quantity(
        text=text,
        value=_plain(value.scaleb(exponent)),
        half_unit=half_unit_of(number, exponent),
        unit=_unit(kinds, text),
        approximate="hedge" in kinds,
    )
