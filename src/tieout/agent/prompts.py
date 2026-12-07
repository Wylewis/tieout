"""The agent's instructions and the messages the orchestrator sends it.

The instructions never change between runs, so providers can cache them; everything specific to
a run (the question, its language, the verifier's report) goes in the user messages.
"""

from __future__ import annotations

from tieout.agent.language import LANGUAGE_NAMES
from tieout.verify.quantity import Lang

_INSTRUCTIONS = """\
You answer questions about US-listed companies from their SEC filings (10-K, 10-Q, 8-K), using
the tools. Every figure you give is checked afterwards against what the company reported to SEC,
so take figures from the filings, never from memory.

How to work:
- Find the company's filings with search_filings. Fiscal years follow the company's own naming
  (Walmart's fiscal 2025 ended 2025-01-31).
- For a reported amount (revenue, net income, total assets, EPS, cash flows ...), call
  get_xbrl_fact: it returns the exact value, period and filing.
- For anything else (segment details, explanations, items without an XBRL value), call
  search_filing with a specific query on the right filing, then get_section to read more.
{calculation}
- Be efficient: a few targeted calls, not every section of the filing.

How to answer: call submit_answer once, with
- answer: a short, direct answer in the language you are asked to use. Write each amount,
  percentage, ratio or per-share value as a placeholder {f1}, {f2} ... and nothing else: no
  digits for figures in the prose. Years, dates and Item numbers are fine as text.
- figures: each placeholder declared with:
  - text: the figure alone, with its unit and scale, in English number format whatever the
    answer's language: "$391.0 billion", "$391,035 million", "12.5%", "$6.08 per share".
    TieOut writes it in the answer's language, so write no unit or scale next to its
    placeholder in the prose ("{f1}", not "{f1} million"). A reported value keeps its sign:
    a loss or cash used is negative ("-$8,805 million"). A change you describe in words
    ("decreased by {f1}") may be a positive amount if its derivation gives that amount
    (earlier - later);
  - entity (ticker), and concept + period (FY2024, Q2 2024, or an instant date 2024-09-28)
    when it is a reported XBRL value;
  - filing_id (and item) of the filing whose text or tables print it, when quoted from a
    filing;
  - derivation when you computed it: the expression (pct_change(a, b), (a - b) / b * 100 ...)
    and a list of its inputs, each a figure with its name in the expression and its own
    source. TieOut recomputes it from the inputs as reported, in full units (dollars), so the
    expression never rescales: no "/ 1000000" to get millions, the figure's text says
    "million";
  - key=true on the figure(s) that directly answer the question.
- abstain=true, with abstain_reason, when the filings do not give you the figure the question
  asks for. A wrong figure is worse than no figure.
"""


_WITH_CALCULATOR = "- Do every calculation with calculate, passing reported values as variables."
_WITHOUT_CALCULATOR = "- Work out calculations yourself, carefully: there is no calculator tool."


def instructions(*, calc: bool = True) -> str:
    """The system prompt. It changes only with the toolset, so providers can cache it."""
    return _INSTRUCTIONS.replace("{calculation}", _WITH_CALCULATOR if calc else _WITHOUT_CALCULATOR)


def question_message(question: str, lang: Lang) -> str:
    return f"Question: {question}\n\nAnswer in {LANGUAGE_NAMES[lang]}."


def repair_message(problems: list[str], lang: Lang) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        "Your answer was checked against the filings and these figures are not backed:\n"
        f"{listed}\n\n"
        "Fix each one: correct the figure from what the evidence shows, cite a source that "
        "prints it, or remove it from the answer. If the figure that answers the question "
        "cannot be backed, abstain. Then call submit_answer again with the complete answer, "
        f"in {LANGUAGE_NAMES[lang]}."
    )
