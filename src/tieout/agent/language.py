"""The question's language decides the answer's: English or Spanish.

A deterministic check, not a model call: Spanish punctuation and accents, and common words of each
language. Ties go to English.
"""

from __future__ import annotations

import re

from tieout.verify.quantity import Lang

_SPANISH_MARKS = re.compile("[\N{INVERTED QUESTION MARK}\N{INVERTED EXCLAMATION MARK}]")
_ACCENTED = "\N{LATIN SMALL LETTER N WITH TILDE}" + "".join(
    "\N{LATIN SMALL LETTER A WITH ACUTE}\N{LATIN SMALL LETTER E WITH ACUTE}"
    "\N{LATIN SMALL LETTER I WITH ACUTE}\N{LATIN SMALL LETTER O WITH ACUTE}"
    "\N{LATIN SMALL LETTER U WITH ACUTE}"
)
_SPANISH_WORDS = re.compile(
    rf"[{_ACCENTED}]|\b(?:cual|cuales|cuanto|cuanta|cuantos|como|que|por|para|del|los|las|"
    r"una|fue|fueron|entre|sobre|segun|ingresos|ventas|utilidad|ganancia|perdida|ejercicio|"
    r"empresa|compania|crecimiento|trimestre|margen|deuda|activos)\b",
    re.I,
)
_ENGLISH_WORDS = re.compile(
    r"\b(?:what|which|how|the|was|were|did|does|is|are|of|for|in|between|revenue|revenues|"
    r"income|sales|earnings|year|quarter|growth|margin|debt|assets|company)\b",
    re.I,
)

LANGUAGE_NAMES: dict[Lang, str] = {"en": "English", "es": "Spanish"}


def detect_language(text: str) -> Lang:
    if _SPANISH_MARKS.search(text):
        return "es"
    spanish = len(_SPANISH_WORDS.findall(text))
    english = len(_ENGLISH_WORDS.findall(text))
    return "es" if spanish > english else "en"
