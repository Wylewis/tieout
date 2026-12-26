"""Checks a draft answer: every figure tied out, nothing left undeclared, the right language.

No language model here: the same draft always gets the same report. The problems it lists are
what the repair round sends back to the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tieout.agent.language import LANGUAGE_NAMES, detect_language
from tieout.agent.schema import PLACEHOLDER_RE, Citation, DraftAnswer, DraftFigure, FigureCheck
from tieout.verify.quantity import Lang
from tieout.verify.tieout import Claim, Evidence, TieOutChecker, TieOutResult

# An amount written as digits: currency, a scale word, a percent sign, or a thousands separator
# or decimal point make it one. Bare integers ("3 segments", "Item 7", "Q2") and years are not.
# A hyphen before it is a minus sign unless it joins two words or numbers ("10-K", "2024-25").
_NUMBER_RE = re.compile(
    r"(?<![\w\-./])"
    r"[-\N{MINUS SIGN}]?"
    r"(?P<currency>(?:US)?[$\N{EURO SIGN}]\s?-?)?"
    r"(?P<number>\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+[.,]\d+|\d+)"
    r"(?P<suffix>\s?(?:%|percent\b|por\s?ciento\b|(?:thousand|million|billion|trillion|"
    r"mil(?:\s+millones)?|millones|billones|x)\b))?"
    r"(?:(?<=%)|(?!\w|-[A-Za-z]))",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(
    r"(?:item|\N{LATIN CAPITAL LETTER I WITH ACUTE}tem|section|secci\N{LATIN SMALL LETTER O WITH "
    r"ACUTE}n|note|nota|part|parte|rule|regla|asc|form|formulario)\s*$",
    re.IGNORECASE,
)


def undeclared_figures(answer: str) -> list[tuple[int, int, str]]:
    """Amounts written into the prose as digits instead of a placeholder: (start, end, text)."""
    blanked = PLACEHOLDER_RE.sub(lambda m: " " * len(m.group()), answer)
    out = []
    for m in _NUMBER_RE.finditer(blanked):
        decorated = m.group("currency") or m.group("suffix")
        separated = not m.group("number").isdigit()
        if not (decorated or separated):
            continue
        if _REFERENCE_RE.search(blanked[: m.start()]):
            continue  # Item 2.02, Note 3.1, ASC 842.10
        out.append((m.start(), m.end(), m.group().strip()))
    return out


def _label(ev: Evidence) -> str:
    if ev.kind == "xbrl_fact":
        filed = f", {ev.form} filed {ev.filed}" if ev.form else ""
        return f"{ev.concept}, {ev.period}{filed}"
    if ev.kind == "calculation":
        return f"calculated: {ev.excerpt}"
    where = [f"{ev.form} filed {ev.filed}" if ev.form else ev.filing_id or "filing"]
    if ev.item:
        where.append(f"Item {ev.item}" if ev.item[:1].isdigit() else ev.item)
    if ev.table_id:
        where.append(f"table {ev.table_id}")
    return ", ".join(where)


def citation_of(result: TieOutResult) -> Citation | None:
    if not result.evidence:
        return None
    ev = result.evidence[0]
    return Citation(kind=ev.kind, label=_label(ev), url=ev.source_url or ev.api_url)


def figure_check(fig: DraftFigure, result: TieOutResult | None) -> FigureCheck:
    if result is None:  # verification is off
        return FigureCheck(
            id=fig.id, text=fig.text, key=fig.key, status=None, reason=None, message="not checked"
        )
    inputs = {name: c for name, r in result.inputs.items() if (c := citation_of(r)) is not None}
    return FigureCheck(
        id=fig.id,
        text=fig.text,
        key=fig.key,
        status=result.status,
        reason=result.reason,
        message=result.message,
        value=result.value,
        citation=citation_of(result),
        inputs=inputs,
        evidence=result.evidence,
        hints=result.hints,
    )


@dataclass
class Report:
    checks: list[FigureCheck]  # the answer's figures, in order of appearance
    undeclared: list[tuple[int, int, str]]
    missing: list[str]  # placeholders without a declared figure
    wrong_language: bool
    problems: list[str] = field(default_factory=list)

    def check(self, fig_id: str) -> FigureCheck | None:
        return next((c for c in self.checks if c.id == fig_id), None)


def used_figures(draft: DraftAnswer) -> tuple[list[DraftFigure], list[str]]:
    """The declared figures the answer uses, in order, and the placeholders nobody declared."""
    declared = {f.id: f for f in draft.figures}
    used, missing = [], []
    for fig_id in dict.fromkeys(draft.placeholders()):
        if fig_id in declared:
            used.append(declared[fig_id])
        else:
            missing.append(fig_id)
    return used, missing


_SPANISH_FIGURE_RE = re.compile(
    r"\b(?:mil|millones|billones|d\N{LATIN SMALL LETTER O WITH ACUTE}lares|dolares|acciones|"
    r"por\s?ciento)\b",
    re.IGNORECASE,
)
ENGLISH_FORMAT_HINT = (
    "Write figure texts in English number format, whatever the answer's language "
    "('$101,832 million', '15.5%'): TieOut writes them in the answer's language."
)


def _problems(report: Report, lang: Lang) -> list[str]:
    out = []
    for c in report.checks:
        if c.status == "unverifiable":
            hints = [*c.hints]
            if _SPANISH_FIGURE_RE.search(c.text):
                hints.insert(0, ENGLISH_FORMAT_HINT)
            shown = "".join(f" Hint: {h}" for h in hints)
            out.append(f"{{{c.id}}} = {c.text}: unverifiable ({c.reason}). {c.message}{shown}")
    out.extend(
        f"{{{fig_id}}} is in the answer but not declared in figures." for fig_id in report.missing
    )
    out.extend(
        f"'{text}' is written into the answer as digits: make it a placeholder and declare it."
        for _, _, text in report.undeclared
    )
    if report.wrong_language:
        out.append(
            f"The answer is not in {LANGUAGE_NAMES[lang]}: write it in {LANGUAGE_NAMES[lang]}."
        )
    return out


async def check_draft(draft: DraftAnswer, lang: Lang, checker: TieOutChecker | None) -> Report:
    """Tie out each figure the answer uses (checker=None: verification off, nothing fetched)."""
    used, missing = used_figures(draft)
    checks = []
    for fig in used:
        result = None
        if checker is not None:
            claim = Claim(  # figures are declared in English number format (see localize)
                **fig.model_dump(include=set(Claim.model_fields) - {"lang", "derivation"}),
                lang="en",
                derivation=fig.derivation,
            )
            result = await checker.check(claim)
        checks.append(figure_check(fig, result))
    prose = PLACEHOLDER_RE.sub(" ", draft.answer)
    report = Report(
        checks=checks,
        undeclared=undeclared_figures(draft.answer),
        missing=missing,
        wrong_language=checker is not None and detect_language(prose) != lang,
    )
    if checker is not None:
        report.problems = _problems(report, lang)
    return report


def backed(check: FigureCheck) -> bool:
    return check.status in {"verified_xbrl", "found_in_text"}


def abstain_reason(report: Report) -> str | None:
    """Why the answer cannot stand, or None. Applies only to a verified report.

    The figures that answer the question (key=true, or every figure when none is marked) must
    all be backed. An answer that states amounts only as undeclared digits cannot be checked,
    so it cannot stand either.
    """
    key = [c for c in report.checks if c.key] or report.checks
    failed = [c for c in key if not backed(c)]
    if failed:
        return "; ".join(f"{c.text} is unverifiable ({c.reason}): {c.message}" for c in failed)
    if report.missing:
        return f"the answer uses figures it does not declare: {', '.join(report.missing)}"
    if not key and report.undeclared:
        shown = ", ".join(text for _, _, text in report.undeclared)
        return (
            f"the answer states figures that are not declared, so they cannot be checked: {shown}"
        )
    return None
