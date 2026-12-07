"""Tool descriptions and argument types shared by the MCP server and the agent.

A model sees the same contract whether it reaches the tools through MCP (`tieout-mcp`) or as
TieOut's own agent, so the two cannot drift apart.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from tieout.calc.engine import FUNCTION_HELP

MAX_FILINGS = 100
MAX_FRAME_ROWS = 100
MAX_SEARCH_HITS = 10

Ticker = Annotated[
    str, Field(description="Ticker (AAPL) or CIK. Exxon Mobil's filings are under CIK 34088.")
]
Concept = Annotated[
    str,
    Field(
        description="A common metric (revenue, net_income, total_assets, eps_diluted, "
        "operating_cash_flow, ...) or an XBRL concept (us-gaap:Assets)."
    ),
]
Unit = Annotated[
    str | None, Field(description="USD, USD/shares, shares, pure. Default: the concept's own.")
]
FilingId = Annotated[str, Field(description="'CIK:ACCESSION', as search_filings returns it.")]
Form = Annotated[str | None, Field(description="10-K, 10-Q or 8-K.")]
Year = Annotated[int | None, Field(description="Year of the period covered.")]
Item = Annotated[str, Field(description="Item 7, MD&A, Risk Factors, 2.02, EX-99.1 ...")]
Page = Annotated[int, Field(ge=1, description="Page of a long section, from 1.")]
FactPeriod = Annotated[
    str,
    Field(
        description="FY2024, Q2 2024, 2024-09-28 (an instant, for balance sheet items) or "
        "2023-10-01..2024-09-28."
    ),
]
FactFiling = Annotated[str | None, Field(description="Only values reported in this filing.")]
Policy = Annotated[
    Literal["latest", "original"],
    Field(description="latest: as most recently reported; original: as first filed."),
]
FramePeriod = Annotated[
    str, Field(description="CY2024, CY2024Q1, or CY2024Q4I (instant, quarter end).")
]
FrameTickers = Annotated[
    list[str] | None, Field(description="Only these companies. Default: the largest.")
]
FrameLimit = Annotated[
    int, Field(ge=1, le=MAX_FRAME_ROWS, description="At most this many companies.")
]
Expression = Annotated[str, Field(description="e.g. pct_change(rev23, rev24) or (a - b) / b * 100")]
Variables = Annotated[
    dict[str, Decimal] | None,
    Field(description="Name to value, e.g. {'rev24': '391035000000'}."),
]
Query = Annotated[
    str,
    Field(
        description="What to find, in the words a filing would use: 'revenue by segment', "
        "'share repurchases during the quarter', 'goodwill impairment'."
    ),
]
Hits = Annotated[
    int, Field(ge=1, le=MAX_SEARCH_HITS, description="How many passages or tables to return.")
]

SEARCH_FILINGS = (
    "A company's 10-K, 10-Q and 8-K filings, newest first. Each carries a filing_id to pass to "
    "get_section, search_filing, get_xbrl_fact and tie_out."
)
GET_SECTION = (
    "One Item of a 10-K or 10-Q (Item 7, MD&A, Risk Factors, Part II Item 1A) or an 8-K Item "
    "or exhibit (2.02, EX-99.1) as text, with tables as Markdown under ids like [Table T12] and "
    "their units. Long sections come in pages; available_items lists what the filing has."
)
SEARCH_FILING = (
    "The passages and tables of one filing that best match a query, each with its Item and "
    "table id: the quick way to find a figure that has no XBRL value (segment details, "
    "explanations, footnotes). Read around a hit with get_section."
)
GET_XBRL_FACT = (
    "The value a company reported to SEC for one concept and fiscal period, with its exact "
    "dates, the filing it comes from and links. Fiscal years follow the company's own naming "
    "(Walmart's FY2025 ended 2025-01-31). A restated value comes with the first-reported one in "
    "alternatives. found=false means SEC has no such value; the hints say what to try."
)
GET_FRAME = (
    "One concept across companies for a calendar period, from SEC frames. Frames use calendar "
    "periods and may carry a rounded figure from a proxy or 8-K, so confirm one company's "
    "number with get_xbrl_fact."
)
CALCULATE = (
    "Exact decimal arithmetic with every step shown. Numbers, variable names, + - * / ** and "
    f"parentheses, and {FUNCTION_HELP}. Percentages are numbers (12.5), not '12.5%'. Pass "
    "reported values as variables to keep them exact."
)
TIE_OUT = (
    "Check a figure against what the company reported: verified_xbrl (an XBRL value agrees at "
    "the precision shown), found_in_text (printed in the cited filing, no XBRL value to "
    "compare), or unverifiable, with a reason (contradicted, scale_mismatch, sign_mismatch, "
    "period_mismatch, no_evidence, ...) and the evidence. Give concept and period to check "
    "XBRL, filing_id to check the text, and a derivation for a computed figure."
)
