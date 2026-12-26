"""The agent's deterministic parts: language, undeclared digits, abstention, rendering."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tieout.agent.language import detect_language
from tieout.agent.localize import localize, spanish_number
from tieout.agent.prompts import instructions, question_message
from tieout.agent.render import render_body, render_text
from tieout.agent.schema import Answer, Citation, DraftAnswer, DraftFigure, FigureCheck
from tieout.agent.verifier import Report, abstain_reason, undeclared_figures, used_figures


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("What was Apple's revenue in fiscal 2024?", "en"),
        (
            "\N{INVERTED QUESTION MARK}Cu\N{LATIN SMALL LETTER A WITH ACUTE}nto "
            "vendi\N{LATIN SMALL LETTER O WITH ACUTE} Apple en 2024?",
            "es",
        ),
        ("Cuales fueron los ingresos de Apple en el ejercicio 2024", "es"),
        ("Apple net income FY2024", "en"),
        ("AAPL", "en"),  # nothing to go on: English
    ],
)
def test_detect_language(text: str, lang: str) -> None:
    assert detect_language(text) == lang


@pytest.mark.parametrize(
    ("answer", "flagged"),
    [
        ("Revenue was $391.0 billion in 2024, up 2.0% from 2023.", ["$391.0 billion", "2.0%"]),
        (
            "Los ingresos fueron 391.035 millones, un 12,5 % "
            "m\N{LATIN SMALL LETTER A WITH ACUTE}s.",
            ["391.035 millones", "12,5 %"],
        ),
        ("It trades at 1.5x and has 3 segments.", ["1.5x"]),
        ("See Item 2.02 and EX-99.1 of the 10-K filed 2024-11-01 for Q3 FY2024.", []),
        ("As of September 28, 2024, Apple had {f1} in cash.", []),
        ("US$ 5 mil millones", ["US$ 5 mil millones"]),
        # A minus sign does not hide a number (missed until decision 056).
        ("Operating income decreased by -7.1% in fiscal 2025.", ["-7.1%"]),
        ("It lost -$703 million, or $-1.19 a share (-0.4%).", ["-$703 million", "$-1.19", "-0.4%"]),
        ("Cay\N{LATIN SMALL LETTER O WITH ACUTE} \N{MINUS SIGN}7,1%.", ["\N{MINUS SIGN}7,1%"]),
        ("Margins of 3%-5%.", ["3%", "-5%"]),
        # Hyphens that join are not signs.
        ("The 10-K for 2024-25, filed 2026-09-26 (0000320193-26-000026), a 3-year plan.", []),
    ],
)
def test_undeclared_figures(answer: str, flagged: list[str]) -> None:
    assert [text for _, _, text in undeclared_figures(answer)] == flagged


def fig(fig_id: str, text: str, *, key: bool = True) -> DraftFigure:
    return DraftFigure(id=fig_id, text=text, key=key)


def check(fig_id: str, text: str, status: str | None, *, key: bool = True) -> FigureCheck:
    return FigureCheck.model_validate(
        {
            "id": fig_id,
            "text": text,
            "key": key,
            "status": status,
            "reason": {"verified_xbrl": "match", "unverifiable": "no_evidence"}.get(status or ""),
            "message": "checked",
            "citation": Citation(kind="xbrl_fact", label="us-gaap:Revenues, FY2024", url="u"),
        }
    )


def report(*checks: FigureCheck, undeclared: int = 0, missing: tuple[str, ...] = ()) -> Report:
    digits = [(0, 3, "$1B")] * undeclared
    return Report(list(checks), digits, list(missing), wrong_language=False)


def test_placeholders_in_order_and_the_undeclared_ones() -> None:
    draft = DraftAnswer(
        answer="{f2} then {f1}, {f2} and {f9}", figures=[fig("f1", "a"), fig("f2", "b")]
    )
    used, missing = used_figures(draft)
    assert [f.id for f in used] == ["f2", "f1"]
    assert missing == ["f9"]


def test_abstains_only_when_a_key_figure_is_not_backed() -> None:
    backed = check("f1", "$391.0 billion", "verified_xbrl")
    side = check("f2", "$96.2 billion", "unverifiable", key=False)
    assert abstain_reason(report(backed, side)) is None
    assert abstain_reason(report(check("f1", "x", "found_in_text"))) is None
    reason = abstain_reason(report(check("f1", "$395.0 billion", "unverifiable"), side))
    assert reason is not None
    assert reason.startswith("$395.0 billion is unverifiable (no_evidence)")
    # No figure marked key: every figure counts.
    assert abstain_reason(report(check("f1", "x", "unverifiable", key=False))) is not None
    # Only undeclared digits: nothing that answers it can be checked.
    assert abstain_reason(report(undeclared=1)) is not None
    assert abstain_reason(report(backed, missing=("f3",))) is not None
    assert abstain_reason(report()) is None  # a qualitative answer stands


def test_render_numbers_figures_and_marks_problems() -> None:
    draft = DraftAnswer(answer="Revenue was {f1}; services {f2}; about $5 billion; {f3}.")
    checks = [
        check("f1", "$391.0 billion", "verified_xbrl"),
        check("f2", "$96.2 billion", "unverifiable", key=False),
    ]
    body = render_body(draft, checks, undeclared_figures(draft.answer), "en")
    assert body == (
        "Revenue was $391.0 billion [1]; services $96.2 billion [2, unverifiable]; "
        "about $5 billion [unverifiable: not declared]; [missing figure]."
    )
    spanish = render_body(draft, checks, [], "es")
    assert "[2, no verificable]" in spanish
    assert "[cifra faltante]" in spanish


def test_sources_list_status_label_and_link() -> None:
    answer = Answer(
        question="q",
        lang="en",
        model="m",
        text="Revenue was $391.0 billion [1].",
        abstained=False,
        figures=[check("f1", "$391.0 billion", "verified_xbrl")],
    )
    assert render_text(answer).splitlines()[-1] == (
        "[1] $391.0 billion: verified in XBRL. us-gaap:Revenues, FY2024 u"
    )


def test_prompts_name_the_language_and_the_toolset() -> None:
    assert question_message("q", "es").endswith("Answer in Spanish.")
    assert "calculate" in instructions(calc=True)
    assert "no calculator" in instructions(calc=False)
    assert "{f1}" in instructions()  # the placeholder syntax survives templating


DOLARES = "d\N{LATIN SMALL LETTER O WITH ACUTE}lares"


@pytest.mark.parametrize(
    ("english", "spanish"),
    [
        ("$101,832 million", f"101.832 millones de {DOLARES}"),
        ("$391.0 billion", f"391,0 mil millones de {DOLARES}"),
        ("$1.2 trillion", f"1,2 billones de {DOLARES}"),
        ("15.5%", "15,5 %"),
        ("-3.2%", "-3,2 %"),
        ("$6.08 per share", f"6,08 {DOLARES} por acci\N{LATIN SMALL LETTER O WITH ACUTE}n"),
        ("15,204 million shares", "15.204 millones de acciones"),
        ("about $5 billion", f"aproximadamente 5 mil millones de {DOLARES}"),
        ("(1,234)", "-1.234"),
        (f"101,832 millones de {DOLARES}", f"101.832 millones de {DOLARES}"),
        (f"$88.1 mil millones de {DOLARES}", f"88,1 mil millones de {DOLARES}"),
        # Kept as written: the rewrite would drop a word, or the text is not one figure.
        ("1.5x", "1.5x"),
        ("$6.08 per diluted share", "$6.08 per diluted share"),
        ("revenue", "revenue"),
    ],
)
def test_localize_to_spanish_keeps_value_and_precision(english: str, spanish: str) -> None:
    assert localize(english, "es") == spanish
    assert localize(english, "en") == english


def test_spanish_number_swaps_separators() -> None:
    assert spanish_number(Decimal("391035.5"), 1) == "391.035,5"
    assert spanish_number(Decimal("-0.25"), 2) == "-0,25"
    assert spanish_number(Decimal(1234), 0) == "1.234"
