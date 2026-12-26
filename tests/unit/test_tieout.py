"""tie_out on synthetic SEC data: one test per status and reason, plus the rules that keep
`verified_xbrl` honest (XBRL disagreements are final; evidence must be as precise as the claim).

The company facts are Apple-shaped (tests/unit/xbrl_data.py): FY2024 revenue 391,035 million;
FY2023 revenue 383,285 million as restated in the FY2024 10-K, 383,933 million as first
reported. The 10-K document (tests/unit/filing_docs.py) prints the same figures.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tests.helpers import FakeSec, submissions
from tests.unit.filing_docs import eight_k, press_release, ten_k
from tests.unit.test_edgar import INDEX_PAGE
from tests.unit.xbrl_data import A24, fake_sec
from tieout.filings.parse import TableData
from tieout.verify.quantity import parse_quantity
from tieout.verify.tieout import (
    Claim,
    Derivation,
    Figure,
    TieOutChecker,
    TieOutResult,
    in_fact_unit,
    period_shape,
    table_figures,
    units_agree,
)

ARCHIVE = "https://www.sec.gov/Archives/edgar/data/320193"
E24 = "0000320193-24-000120"
K = f"320193:{A24}"
E = f"320193:{E24}"

pytestmark = pytest.mark.anyio


def _sec() -> FakeSec:
    sec = fake_sec()
    sec.json(
        "https://data.sec.gov/submissions/CIK0000320193.json",
        submissions(
            320193,
            "Apple Inc.",
            [
                (A24, "10-K", "2024-11-01", "2024-09-28", "k.htm"),
                (E24, "8-K", "2024-10-31", "2024-10-31", "e.htm"),
            ],
        ),
    )
    sec.bytes(f"{ARCHIVE}/000032019324000123/k.htm", ten_k())
    sec.bytes(f"{ARCHIVE}/000032019324000120/e.htm", eight_k())
    sec.bytes(f"{ARCHIVE}/000032019324000120/{E24}-index.htm", INDEX_PAGE)
    sec.bytes(f"{ARCHIVE}/000032019324000120/ex991.htm", press_release())
    return sec


@pytest.fixture
def checker(tmp_path: Path) -> TieOutChecker:
    return TieOutChecker(_sec().api(tmp_path))


def _claim(text: str, **fields: Any) -> Claim:
    return Claim(text=text, **fields)


REV24 = {"entity": "AAPL", "concept": "revenue", "period": "FY2024"}
REV23 = {"entity": "AAPL", "concept": "revenue", "period": "FY2023"}
EPS24 = {"entity": "AAPL", "concept": "eps_diluted", "period": "FY2024"}
ASSETS = {"entity": "AAPL", "concept": "total_assets", "period": "2024-09-28"}
FY2030 = {**REV24, "period": "FY2030"}
UNTAGGED = {"filing_id": K, "concept": "us-gaap:NotReported", "period": "FY2024"}
V, T, U = "verified_xbrl", "found_in_text", "unverifiable"

CASES: list[tuple[str, dict[str, Any], str, str]] = [
    # XBRL: agreement at the stated precision, in any spelling
    ("$391.0 billion", REV24, V, "match"),
    ("$391,035 million", REV24, V, "match"),
    ("$391 billion", REV24, V, "match"),
    ("391.035 millones de dolares", {**REV24, "lang": "es"}, V, "match"),
    ("391,0 mil millones", {**REV24, "lang": "es"}, V, "match"),
    ("$6.08", EPS24, V, "match"),
    ("$364,980 million", ASSETS, V, "match"),
    ("$383.9 billion", REV23, V, "matches_alternative"),  # as first reported
    # XBRL: disagreements, each named
    ("$394.9 billion", REV24, U, "contradicted"),  # +1%
    ("$391.1 billion", REV24, U, "contradicted"),  # one tick past the rounding
    ("$391,036 million", REV24, U, "contradicted"),
    ("$391,035", REV24, U, "scale_mismatch"),  # millions without saying so
    ("$391.0 trillion", REV24, U, "scale_mismatch"),
    ("-$391.0 billion", REV24, U, "sign_mismatch"),
    ("$391.0 billion", REV23, U, "period_mismatch"),  # wrong year
    ("$391.0 billion", FY2030, U, "period_mismatch"),
    ("$100 billion", FY2030, U, "no_evidence"),
    # Q1 FY2025's revenue: a quarter's value is no other year's, so not a period mismatch
    ("$124.3 billion", REV24, U, "contradicted"),
    ("$124.3 billion", FY2030, U, "no_evidence"),
    ("12.5%", REV24, U, "unit_mismatch"),
    ("6.08 shares", EPS24, U, "unit_mismatch"),
    # the filing text, when there is no XBRL value to compare with
    ("$391,035 million", {"filing_id": K}, T, "text_match"),
    ("$391.0 billion", {"filing_id": K, "item": "7"}, T, "text_match"),
    ("2%", {"filing_id": K, "item": "MD&A"}, T, "text_match"),
    ("$6.08", {"filing_id": K, "item": "8"}, T, "text_match"),  # per-share row
    ("24.1%", {"filing_id": K, "item": "8"}, T, "text_match"),
    ("$94.9 billion", {"filing_id": E, "item": "EX-99.1"}, T, "text_match"),
    ("2.0%", {"filing_id": K, "item": "7"}, U, "no_evidence"),  # more precise than "2%"
    ("$391,035", {"filing_id": K}, U, "no_evidence"),  # the table is in millions
    ("$391,035 million", UNTAGGED, T, "text_match"),
    # a disagreement in XBRL is final, even when the number is printed in the cited filing
    ("$391,035 million", {**REV23, "filing_id": K}, U, "period_mismatch"),
    ("$999.9 billion", {**FY2030, "filing_id": K}, U, "no_evidence"),
    # claims that cannot be checked as stated
    ("more than $1 billion", REV24, U, "unparseable"),
    ("$1 billion", {**REV24, "entity": "NOPE"}, U, "invalid_claim"),
    ("$1 billion", {**REV24, "period": "next year"}, U, "invalid_claim"),
    ("$1 billion", {**REV24, "concept": "net income!"}, U, "invalid_claim"),
    ("$1 billion", {"filing_id": K, "item": "Item 99"}, U, "invalid_claim"),
    ("$1 billion", {"filing_id": "not-an-id"}, U, "invalid_claim"),
    ("$1 billion", {"entity": "AAPL"}, U, "no_evidence"),
    ("$391,035 million", {"entity": "WMT", "filing_id": K}, U, "entity_mismatch"),
]  # fmt: skip


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c[0]}-{c[3]}")
async def test_verdicts(checker: TieOutChecker, case: tuple[str, dict[str, Any], str, str]) -> None:
    text, fields, status, reason = case
    result = await checker.check(_claim(text, **fields))
    assert (result.status, result.reason) == (status, reason), result.message
    if status != "unverifiable":
        assert result.evidence


async def test_verified_evidence_points_at_the_filing(checker: TieOutChecker) -> None:
    result = await checker.check(_claim("$391.0 billion", **REV24))
    (fact,) = result.evidence
    assert fact.kind == "xbrl_fact"
    assert fact.value == Decimal(391_035_000_000)
    assert fact.concept == "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
    assert fact.period == "FY2024 (2023-10-01..2024-09-28)"
    assert fact.filing_id == K
    assert fact.source_url == f"{ARCHIVE}/000032019324000123/{A24}-index.htm"
    assert fact.api_url is not None
    assert result.value == Decimal(391_000_000_000)
    assert result.precision == Decimal(50_000_000)


async def test_alternative_shows_both_values(checker: TieOutChecker) -> None:
    result = await checker.check(_claim("$383.9 billion", **REV23))
    assert [e.value for e in result.evidence] == [
        Decimal(383_933_000_000),
        Decimal(383_285_000_000),
    ]
    assert "restated" in result.message


async def test_period_mismatch_names_the_period_it_belongs_to(checker: TieOutChecker) -> None:
    result = await checker.check(_claim("$391,035 million", **REV23, filing_id=K))
    assert result.evidence[0].period == "FY2024 (2023-10-01..2024-09-28)"
    assert "matches FY2024" in result.message
    assert result.evidence[-1].value == Decimal(383_285_000_000)  # what FY2023 actually was


async def test_text_evidence_says_where(checker: TieOutChecker) -> None:
    table = await checker.check(_claim("$391,035 million", filing_id=K))
    assert table.evidence[0].kind == "filing_table"
    assert table.evidence[0].item == "8"
    assert table.evidence[0].table_id == "T1"
    assert "Total net sales" in (table.evidence[0].excerpt or "")
    prose = await checker.check(_claim("$391.0 billion", filing_id=K, item="7"))
    assert prose.evidence[0].kind == "filing_text"
    assert "increased 2% to $391.0 billion" in (prose.evidence[0].excerpt or "")
    assert prose.evidence[0].source_url == f"{ARCHIVE}/000032019324000123/k.htm"


async def test_no_xbrl_value_then_not_in_text(checker: TieOutChecker) -> None:
    result = await checker.check(
        _claim("$999.9 billion", **{**REV24, "period": "FY2030"}, filing_id=K)
    )
    assert "not printed in the cited filing either" in result.message


async def test_documents_are_parsed_once(tmp_path: Path) -> None:
    sec = _sec()
    checker = TieOutChecker(sec.api(tmp_path))
    await checker.check(_claim("$391,035 million", filing_id=K))
    before = len(sec.requests)
    await checker.check(_claim("$383,285 million", filing_id=K))
    assert len(sec.requests) == before


# Derived figures -------------------------------------------------------------------------------


def _growth(
    text: str, expression: str = "pct_change(a, b)", inputs: dict[str, Figure] | None = None
) -> Claim:
    figures = inputs or {
        "a": Figure(text="$383.3 billion", **REV23),
        "b": Figure(text="$391.0 billion", **REV24),
    }
    # The mapping form, {name: figure}, still accepted and turned into the named list.
    derivation = Derivation.model_validate({"expression": expression, "inputs": figures})
    return Claim(text=text, derivation=derivation)


async def test_derived_figure_is_recomputed_from_reported_values(checker: TieOutChecker) -> None:
    result = await checker.check(_growth("2.0%"))
    assert (result.status, result.reason) == ("verified_xbrl", "match")
    assert result.evidence[0].kind == "calculation"
    assert result.evidence[0].value == Decimal("2.021994077514121345734897008753278")
    assert {n: r.reason for n, r in result.inputs.items()} == {"a": "match", "b": "match"}


async def test_derived_figure_from_rounded_inputs_is_flagged(checker: TieOutChecker) -> None:
    result = await checker.check(_growth("2.01%"))  # pct_change(383.3, 391.0) = 2.0089
    assert (result.status, result.reason) == ("unverifiable", "calc_mismatch")
    assert any("inputs as written" in h for h in result.hints)


async def test_ratio_against_a_percentage_gets_a_hint(checker: TieOutChecker) -> None:
    result = await checker.check(_growth("2.0%", "b / a - 1"))
    assert result.reason == "calc_mismatch"
    assert any("multiply by 100" in h for h in result.hints)
    assert (await checker.check(_growth("0.0202", "b / a - 1"))).reason == "match"


CHANGE = {
    "a": Figure(text="$383,285 million", **REV23),
    "b": Figure(text="$391,035 million", **REV24),
}


@pytest.mark.parametrize(
    ("text", "expression", "rescale", "sign"),
    [
        ("$7,750 million", "(b - a) / 1000000", True, False),  # rescaled: 7,750 dollars
        ("$7,750 million", "a - b", False, True),  # an increase computed as a decrease
        ("$7,750 million", "(a - b) / 1000000", True, True),
        ("$7,751 million", "b - a", False, False),  # just wrong: no hint
    ],
)
async def test_rescaled_or_reversed_derivations_get_hints(
    checker: TieOutChecker, text: str, expression: str, rescale: bool, sign: bool
) -> None:
    """Six right answers in the baseline divided full amounts by a million inside their
    derivation; two stated a decrease as a magnitude against `later - earlier`."""
    result = await checker.check(_growth(text, expression, dict(CHANGE)))
    assert (result.status, result.reason) == ("unverifiable", "calc_mismatch")
    assert any("rescales" in h for h in result.hints) == rescale
    assert any("opposite sign" in h for h in result.hints) == sign


@pytest.mark.parametrize(
    ("text", "expression"), [("$7,750 million", "b - a"), ("-$7,750 million", "a - b")]
)
async def test_a_change_ties_out_when_its_sign_follows_the_expression(
    checker: TieOutChecker, text: str, expression: str
) -> None:
    result = await checker.check(_growth(text, expression, dict(CHANGE)))
    assert result.reason == "match"


async def test_derived_figure_takes_the_weakest_input(checker: TieOutChecker) -> None:
    claim = _growth(
        "$7,750 million",
        "b - a",
        {
            "a": Figure(text="$383,285 million", **REV23),
            "b": Figure(text="$391,035 million", filing_id=K, item="8"),  # printed only
        },
    )
    result = await checker.check(claim)
    assert (result.status, result.reason) == ("found_in_text", "match")


@pytest.mark.parametrize(
    ("inputs", "reason", "failed"),
    [
        ({"a": Figure(text="$999 billion", **REV23)}, "input_unverifiable", "contradicted"),
        ({"a": Figure(text="over $1 billion", **REV23)}, "input_unverifiable", "unparseable"),
    ],
)
async def test_unbacked_inputs_sink_the_figure(
    checker: TieOutChecker, inputs: dict[str, Figure], reason: str, failed: str
) -> None:
    inputs["b"] = Figure(text="$391.0 billion", **REV24)
    result = await checker.check(_growth("2.0%", inputs=inputs))
    assert (result.status, result.reason) == ("unverifiable", reason)
    assert result.inputs["a"].reason == failed


async def test_bad_derivations(checker: TieOutChecker) -> None:
    assert (await checker.check(_growth("2.0%", "a +* b"))).reason == "invalid_claim"
    assert (await checker.check(_growth("2.0%", "a + c"))).reason == "invalid_claim"
    empty = Claim(text="2.0%", derivation=Derivation(expression="1", inputs=[]))
    assert (await checker.check(empty)).reason == "invalid_claim"
    twice = Derivation.model_validate(
        {
            "expression": "pct_change(a, b)",
            "inputs": [
                {"name": "a", "text": "$383.3 billion", **REV23},
                {"name": "a", "text": "$391.0 billion", **REV24},
            ],
        }
    )
    result = await checker.check(Claim(text="2.0%", derivation=twice))
    assert (result.reason, result.message) == ("invalid_claim", "each input name once; repeated: a")


def test_derivation_inputs_are_a_named_list_and_a_mapping_is_accepted() -> None:
    listed = Derivation.model_validate(
        {
            "expression": "pct_change(a, b)",
            "inputs": [
                {"name": "a", "text": "$383.3 billion", **REV23},
                {"name": "b", "text": "$391.0 billion", **REV24},
            ],
        }
    )
    mapped = Derivation(
        expression="pct_change(a, b)",
        inputs={  # type: ignore[arg-type]  # the mapping form, converted on validation
            "a": Figure(text="$383.3 billion", **REV23),
            "b": {"text": "$391.0 billion", **REV24},
        },
    )
    assert listed == mapped
    schema = Derivation.model_json_schema()
    assert schema["properties"]["inputs"]["type"] == "array"
    with pytest.raises(ValidationError):
        Derivation.model_validate({"expression": "a", "inputs": [{"text": "$1"}]})  # no name


async def test_results_serialize_for_tools(checker: TieOutChecker) -> None:
    result = await checker.check(_growth("2.0%"))
    again = TieOutResult.model_validate_json(result.model_dump_json())
    assert again == result


# Units and tables ------------------------------------------------------------------------------


def test_units() -> None:
    assert in_fact_unit(parse_quantity("12.5%"), "pure") == (Decimal("0.125"), Decimal("0.0005"))
    assert in_fact_unit(parse_quantity("12.5%"), "USD") is None
    assert in_fact_unit(parse_quantity("$6.08"), "USD-per-shares") is not None
    assert in_fact_unit(parse_quantity("6 shares"), "USD") is None
    assert units_agree("USD", "number")
    assert units_agree("USD/shares", "USD")
    assert not units_agree("percent", "number")
    assert not units_agree("shares", "USD")


def test_table_figures_apply_scale_except_per_share_rows() -> None:
    table = TableData(
        table_id="T9",
        caption="(In millions, except per-share amounts)",
        scale=Decimal(1_000_000),
        rows=[
            ["", "2024", "2023"],
            ["Net income", "$93,736", "$96,995"],
            ["Earnings per share:"],
            ["Diluted", "$6.08", "$6.13"],
            ["Gross margin", "46.2%", "44.1%"],
            ["Restructuring", "\N{EM DASH}", "\N{EM DASH}"],
        ],
    )
    figures = {(f.value, f.unit) for f in table_figures(table, 0)}
    assert (Decimal(93_736_000_000), "number") in figures
    assert (Decimal("6.08"), "number") in figures
    assert (Decimal(6_080_000), "number") not in figures
    assert (Decimal("46.2"), "percent") in figures
    assert all(value != 0 for value, _ in figures)  # dashes are not figures


def test_money_tables_without_units_back_no_large_figures() -> None:
    """A table with dollar amounts but no units is in thousands or millions: "$1,790" there
    must not back a claim of $1,790. Small amounts and other tables without units still count."""
    money = TableData(
        table_id="T83",
        caption=None,
        scale=None,
        rows=[
            ["", "December 31, 2024"],
            ["Derivative assets", "$1,790"],
            ["Netting", "1,676"],
            ["Average price paid", "$67.25"],
        ],
    )
    values = {f.value for f in table_figures(money, 0)}
    assert values == {Decimal("67.25")}
    stores = TableData(
        table_id="T3", caption=None, scale=None, rows=[["", "Units"], ["Walmart U.S.", "3,566"]]
    )
    assert [f.value for f in table_figures(stores, 0)] == [Decimal(3566)]


@pytest.mark.parametrize(
    ("start", "end", "shape"),
    [
        (None, date(2024, 9, 28), "instant"),
        (date(2023, 10, 1), date(2024, 9, 28), "annual"),
        (date(2024, 9, 29), date(2024, 12, 28), "quarter"),
        (date(2024, 9, 29), date(2025, 3, 29), "6 months"),
        (date(2024, 9, 29), date(2025, 6, 28), "9 months"),
    ],
)
def test_period_shape(start: date | None, end: date, shape: str) -> None:
    assert period_shape(start, end) == shape
