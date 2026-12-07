"""Figures written in the answer's language, by code.

The model declares every figure in English number format, whatever the answer's language:
"$101,832 million" means one thing, while "101,832 millones" is 101.832 million in Spain and
101,832 million in Mexico. A Spanish answer gets its figures rewritten here, with the precision
they were stated at: "$101,832 million" becomes "101.832 millones de dolares" and "$391.0
billion" becomes "391,0 mil millones de dolares" (with the accent).

A rewrite is kept only if reading it back as Spanish gives the same value, precision and unit.
"""

from __future__ import annotations

import re
from decimal import Decimal

from tieout.verify.quantity import Lang, Quantity, QuantityError, parse_quantity

O_ACUTE = "\N{LATIN SMALL LETTER O WITH ACUTE}"
# Scale words a figure may be declared with, longest first ("mil millones" before "mil").
_SCALE_RE = re.compile(
    r"\b(mil\s+millones|trillions?|billions?|millions?|thousands?|billones|millones|mil)\b",
    re.IGNORECASE,
)
_EXPONENTS = {
    "thousand": 3,
    "million": 6,
    "billion": 9,
    "trillion": 12,
    "mil": 3,
    "millones": 6,
    "mil millones": 9,
    "billones": 12,
}
_ES_SCALE = {0: "", 3: "mil", 6: "millones", 9: "mil millones", 12: "billones"}
_ES_CURRENCY = {
    "USD": "d\N{LATIN SMALL LETTER O WITH ACUTE}lares",
    "EUR": "euros",
    "GBP": "libras esterlinas",
}
_PER_SHARE = "por acci\N{LATIN SMALL LETTER O WITH ACUTE}n"
# Everything the rewrite accounts for; any other word ("1.5x", "per diluted share", "basis
# points") would be lost, so such figures keep their text.
_KNOWN_RE = re.compile(
    r"[\d.,$()%\s\-+]|\b(?:thousand|million|billion|trillion)s?\b|\bper share\b|\bshares\b"
    r"|\bpercent\b|\b(?:about|approximately|roughly)\b|\b(?:US|USD|dollars)\b"
    rf"|\b(?:mil|millones|billones|d[o{O_ACUTE}]lares|acciones|de|aproximadamente)\b"
    rf"|\bpor (?:acci[o{O_ACUTE}]n|ciento)\b",
    re.IGNORECASE,
)


def _exponent(word: str) -> int:
    word = re.sub(r"\s+", " ", word.lower())
    return _EXPONENTS.get(word) or _EXPONENTS[word.removesuffix("s")]  # millions -> million


def spanish_number(value: Decimal, decimals: int) -> str:
    """391035.5 with 1 decimal -> '391.035,5' (period groups thousands, comma marks decimals)."""
    english = f"{abs(value):,.{decimals}f}"
    return ("-" if value < 0 else "") + english.translate(str.maketrans(",.", ".,"))


def _decimals(step: Decimal) -> int:
    exponent = step.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _spanish(q: Quantity, exponent: int) -> str | None:
    number = spanish_number(
        q.value.scaleb(-exponent), _decimals((q.half_unit * 2).scaleb(-exponent))
    )
    scale = _ES_SCALE.get(exponent)
    if scale is None:
        return None
    if q.unit == "percent":
        return f"{number} %" if exponent == 0 else None
    if q.unit == "USD/shares":
        return f"{number} {_ES_CURRENCY['USD']} {_PER_SHARE}" if exponent == 0 else None
    noun = _ES_CURRENCY.get(q.unit) or ("acciones" if q.unit == "shares" else "")
    if not scale:
        return f"{number} {noun}".strip()
    if not noun:
        return f"{number} {scale}"
    joiner = " " if scale == "mil" else " de "  # "5 mil dolares", "5 millones de dolares"
    return f"{number} {scale}{joiner}{noun}"


def localize(text: str, lang: Lang) -> str:
    """The figure as it reads in `lang`; the text unchanged when it cannot be rewritten exactly."""
    if lang == "en" or _KNOWN_RE.sub("", text):
        return text
    try:
        q = parse_quantity(text, "en")
    except QuantityError:
        return text
    m = _SCALE_RE.search(text)
    spanish = _spanish(q, _exponent(m.group(1)) if m else 0)
    if spanish is None:
        return text
    if q.approximate:
        spanish = f"aproximadamente {spanish}"
    try:
        back = parse_quantity(spanish, "es")
    except QuantityError:
        return text
    same = (back.value, back.half_unit, back.unit) == (q.value, q.half_unit, q.unit)
    return spanish if same else text
