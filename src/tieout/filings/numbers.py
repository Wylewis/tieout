"""Parse numbers the way financial statements print them.

Handles "$1,234", "(1,234)" and "-2%" (both negative), "12.5%" and a lone dash (nil, read as
zero).
Returns Decimal, never float.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DASHES = frozenset({"-", "\N{EN DASH}", "\N{EM DASH}", "\N{FIGURE DASH}", "\N{HORIZONTAL BAR}"})
_NUMBER_RE = re.compile(
    r"^(?P<minus>[-\N{MINUS SIGN}\N{EN DASH}])?\(?\s*[$\N{EURO SIGN}\N{POUND SIGN}]?\s*\(?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"\s*\)?\s*(?P<pct>%)?\s*\)?$"
)


def parse_number(text: str) -> Decimal | None:
    """'$(1,234.5)' → Decimal('-1234.5'); '12.5%' → Decimal('12.5'); a lone dash → Decimal('0')."""
    t = text.strip().replace("\N{NO-BREAK SPACE}", " ")
    if not t:
        return None
    if t in DASHES:
        return Decimal(0)
    m = _NUMBER_RE.match(t)
    if not m:
        return None
    try:
        value = Decimal(m.group("num").replace(",", ""))
    except InvalidOperation:  # pragma: no cover - the regex only admits valid literals
        return None
    negative = m.group("minus") is not None or ("(" in t and ")" in t)
    return -value if negative else value


_WORD = r"(thousands|millions|billions)\b"
_SCALE_RE = re.compile(
    rf"\bin\s+(?:\$\s*)?{_WORD}"  # "(In millions, except ...)", "dollars in thousands"
    rf"|\(\s*(?:\$\s*)?{_WORD}"  # "(millions, except footnotes)", "($ millions)"
    rf"|^\W*{_WORD}\s+of\s+(?:u\.s\.\s+)?dollars\b",  # "Millions of dollars" heading a table
    re.I,
)
# A line that states the units of what follows: "Millions of dollars, except per-share amounts",
# "(In millions, except per share data)", "(Dollars in millions)".
_UNITS_LINE_RE = re.compile(
    r"^\W*(?:\(\s*)?(?:\$\s*)?(?:(?:u\.s\.\s+)?dollars\s+)?(?:in\s+)?(?:\$\s*)?"
    rf"{_WORD}\s*(?:of\s+(?:u\.s\.\s+)?dollars\b|[,)]|$)",  # not "Millions of customers ..."
    re.I,
)
_UNLESS_RE = re.compile(r"\bunless\s+otherwise\s+(?:specified|stated|noted|indicated)\b", re.I)
UNITS_LINE_CHARS = 120
_SCALES = {"thousands": Decimal(1_000), "millions": Decimal(1_000_000), "billions": Decimal(10**9)}


def detect_scale(text: str) -> Decimal | None:
    """'(In millions, except per-share amounts)', '(millions)', 'Millions of dollars'
    → Decimal(1000000)."""
    m = _SCALE_RE.search(text)
    return _SCALES[next(g for g in m.groups() if g).lower()] if m else None


def declared_scale(text: str) -> Decimal | None:
    """The units a line or sentence states for everything after it, if it states them: a units
    line ("Millions of dollars, except per-share amounts") or a sentence such as "All amounts
    are presented in millions of dollars, unless otherwise specified." """
    if len(text) <= UNITS_LINE_CHARS and (m := _UNITS_LINE_RE.match(text)):
        return _SCALES[m.group(1).lower()]
    for sentence in re.split(r"(?<=\.)\s+", text):
        if _UNLESS_RE.search(sentence) and (scale := detect_scale(sentence)) is not None:
            return scale
    return None
