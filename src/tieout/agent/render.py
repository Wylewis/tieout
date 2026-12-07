"""The answer a person reads: figures in place, each numbered, with its status and source."""

from __future__ import annotations

from tieout.agent.localize import localize
from tieout.agent.schema import PLACEHOLDER_RE, Answer, DraftAnswer, FigureCheck
from tieout.verify.quantity import Lang
from tieout.verify.tieout import Status

STATUS_LABELS: dict[Lang, dict[Status | None, str]] = {
    "en": {
        "verified_xbrl": "verified in XBRL",
        "found_in_text": "found in the filing text",
        "unverifiable": "unverifiable",
        None: "not checked",
    },
    "es": {
        "verified_xbrl": "verificado en XBRL",
        "found_in_text": "encontrado en el texto del filing",
        "unverifiable": "no verificable",
        None: "sin verificar",
    },
}
UNDECLARED: dict[Lang, str] = {
    "en": "unverifiable: not declared",
    "es": "no verificable: no declarada",
}
MISSING: dict[Lang, str] = {"en": "missing figure", "es": "cifra faltante"}
ABSTAIN: dict[Lang, str] = {
    "en": "I can't answer this with figures backed by the filings.",
    "es": "No puedo responder esto con cifras respaldadas por los filings.",
}
STOPPED: dict[Lang, str] = {
    "en": "No answer: the run stopped before finishing.",
    "es": "Sin respuesta: la ejecuci\N{LATIN SMALL LETTER O WITH ACUTE}n se detuvo antes de "
    "terminar.",
}
SOURCES: dict[Lang, str] = {"en": "Sources", "es": "Fuentes"}


def render_body(
    draft: DraftAnswer,
    checks: list[FigureCheck],
    undeclared: list[tuple[int, int, str]],
    lang: Lang,
) -> str:
    """The answer with each placeholder replaced by its figure and citation number.

    Figures are written in the answer's language. Unverifiable figures say so next to the
    number; digits the model wrote without declaring them are marked too, when checked.
    """
    number = {c.id: n for n, c in enumerate(checks, 1)}
    by_id = {c.id: c for c in checks}
    spans: list[tuple[int, int, str]] = []
    for m in PLACEHOLDER_RE.finditer(draft.answer):
        check = by_id.get(m.group(1))
        if check is None:
            spans.append((m.start(), m.end(), f"[{MISSING[lang]}]"))
            continue
        note = f", {STATUS_LABELS[lang]['unverifiable']}" if check.status == "unverifiable" else ""
        shown = localize(check.text, lang)
        spans.append((m.start(), m.end(), f"{shown} [{number[check.id]}{note}]"))
    for start, end, text in undeclared:
        spans.append((start, end, f"{text} [{UNDECLARED[lang]}]"))
    out, at = [], 0
    for start, end, replacement in sorted(spans):
        out += [draft.answer[at:start], replacement]
        at = end
    out.append(draft.answer[at:])
    return "".join(out)


def source_lines(answer: Answer) -> list[str]:
    """One line per figure: number, status, where it is backed, link."""
    labels = STATUS_LABELS[answer.lang]
    lines = []
    for n, c in enumerate(answer.figures, 1):
        status = labels[c.status]
        if c.status == "unverifiable":
            status += f" ({c.reason}): {c.message}"
        line = f"[{n}] {localize(c.text, answer.lang)}: {status}"
        if c.citation is not None and c.status != "unverifiable":
            line += f". {c.citation.label}"
            if c.citation.url:
                line += f" {c.citation.url}"
        lines.append(line)
        for name, cited in c.inputs.items():
            lines.append(f"    {name}: {cited.label}" + (f" {cited.url}" if cited.url else ""))
    return lines


def render_text(answer: Answer) -> str:
    """Body, then the sources: what `tieout ask` prints."""
    lines = source_lines(answer)
    if not lines:
        return answer.text
    return f"{answer.text}\n\n{SOURCES[answer.lang]}:\n" + "\n".join(lines)
