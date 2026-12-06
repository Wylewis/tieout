"""Parse numbers the way financial statements print them.

Handles "$1,234", "(1,234)" (negative), "12.5%" and a lone dash (nil, read as zero).
Returns Decimal, never float.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DASHES = frozenset({"-", "\N{EN DASH}", "\N{EM DASH}", "\N{FIGURE DASH}", "\N{HORIZONTAL BAR}"})
_NUMBER_RE = re.compile(
    r"^\(?\s*[$\N{EURO SIGN}\N{POUND SIGN}]?\s*\(?\s*"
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
    negative = "(" in t and ")" in t
    return -value if negative else value


_SCALE_RE = re.compile(r"\bin\s+(thousands|millions|billions)\b", re.I)
_SCALES = {"thousands": Decimal(1_000), "millions": Decimal(1_000_000), "billions": Decimal(10**9)}


def detect_scale(text: str) -> Decimal | None:
    """'(In millions, except per-share amounts)' → Decimal(1000000)."""
    m = _SCALE_RE.search(text)
    return _SCALES[m.group(1).lower()] if m else None
