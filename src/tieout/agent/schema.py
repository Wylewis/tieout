"""What the model submits (`DraftAnswer`) and what TieOut returns (`Answer`).

The model never writes a figure into its prose: it writes a placeholder (`{f1}`) and declares the
figure apart, with where it comes from. That makes every figure checkable, and any amount left in
the prose undeclared, which the verifier flags.
"""

from __future__ import annotations

import re
from decimal import Decimal

from pydantic import BaseModel, Field

from tieout.verify.quantity import Lang
from tieout.verify.tieout import Derivation, Evidence, Figure, Reason, Status

PLACEHOLDER_RE = re.compile(r"\{(f\d+)\}")


class DraftFigure(Figure):
    """A figure of the answer and the source it is said to come from."""

    id: str = Field(pattern=r"^f\d+$", description="f1, f2, ...: written as {f1} in the answer.")
    key: bool = Field(
        default=False,
        description="True for the figure(s) that directly answer the question.",
    )
    derivation: Derivation | None = Field(
        default=None,
        description="For a computed figure (growth, margin, ratio): the calculate() expression "
        "and each input as a reported figure with its source.",
    )


class DraftAnswer(BaseModel):
    answer: str = Field(
        description="The answer in the requested language, with every amount, percentage, "
        "ratio and per-share value written as its placeholder ({f1}). Years, dates and Item "
        "numbers are written out."
    )
    figures: list[DraftFigure] = Field(
        default_factory=list, description="Every placeholder of the answer, declared once."
    )
    abstain: bool = Field(
        default=False,
        description="True when the filings do not back the figure the question asks for.",
    )
    abstain_reason: str | None = Field(
        default=None, description="Why not, when abstaining: what was looked for and not found."
    )

    def placeholders(self) -> list[str]:
        return PLACEHOLDER_RE.findall(self.answer)


class Citation(BaseModel):
    """Where a figure is backed: a person can open `url` and find it."""

    kind: str  # xbrl_fact | filing_text | filing_table | calculation
    label: str  # "us-gaap:Revenues, FY2024, 10-K filed 2024-11-01"
    url: str | None = None


class FigureCheck(BaseModel):
    id: str
    text: str
    key: bool
    status: Status | None  # None: verification was turned off
    reason: Reason | None
    message: str
    value: Decimal | None = None
    citation: Citation | None = None
    inputs: dict[str, Citation] = {}  # a computed figure: where each input is backed
    evidence: list[Evidence] = []
    hints: list[str] = []


class RunCost(BaseModel):
    requests: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    usd: Decimal | None = None  # None when the model has no known price (local models: 0)


class Answer(BaseModel):
    question: str
    lang: Lang
    model: str
    text: str  # rendered: figures in place, each with its status and citation number
    abstained: bool
    abstain_reason: str | None = None
    figures: list[FigureCheck] = []
    undeclared: list[str] = []  # amounts written into the prose without a declared figure
    repaired: bool = False  # a second draft was asked for after verification
    draft: DraftAnswer | None = None  # the final draft, as submitted
    cost: RunCost = RunCost()
    seconds: float = 0.0
    trace_path: str | None = None
    error: str | None = None  # the run stopped: budget, model or tool failure
