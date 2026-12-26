from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from tests.unit.filing_docs import (
    LEGACY_HTML,
    eight_k,
    press_release,
    ten_k,
    ten_k_f_pages,
    ten_k_financial_section_inside_item_14,
    ten_q,
)
from tieout.filings.parse import InlineFact, ParsedDocument, TableData, parse_document


@pytest.fixture(scope="module")
def doc() -> ParsedDocument:
    return parse_document(ten_k())


def _fact(doc: ParsedDocument, fact_id: str) -> InlineFact:
    return next(f for f in doc.facts if f.fact_id == fact_id)


def test_form_and_dei_come_from_hidden_header(doc: ParsedDocument) -> None:
    assert doc.form == "10-K"
    assert doc.dei["DocumentType"] == "10-K"
    assert doc.dei["EntityRegistrantName"] == "Example Corp"


def test_header_is_never_text(doc: ParsedDocument) -> None:
    text = " ".join(b.text for b in doc.blocks)
    assert "15,115,823,000" not in text
    assert "0000320193" not in text
    hidden = _fact(doc, "hidden-shares")
    assert hidden.hidden
    assert hidden.value == Decimal(15115823000)
    assert hidden.unit == "shares"
    assert hidden.period_start is None
    assert hidden.period_end == date(2024, 10, 18)
    assert hidden.item is None


def test_items_skip_the_table_of_contents(doc: ParsedDocument) -> None:
    assert list(doc.sections) == ["1", "1A", "7", "8", "10", "11", "12", "13", "14", "15"]
    assert doc.sections["1"].title == "Business"
    assert doc.sections["7"].title.startswith(
        "Management\N{RIGHT SINGLE QUOTATION MARK}s Discussion"
    )
    # The TOC lines are before Item 1, outside every section.
    first = doc.sections["1"].spans[0][0]
    assert any(b.text.startswith("Item 1A. Risk Factors 5") for b in doc.blocks[:first])
    # "ITEM 15." alone on its line: the title is the line after it.
    assert doc.sections["15"].title == "EXHIBIT AND FINANCIAL STATEMENT SCHEDULES"
    assert doc.sections["10"].title.startswith("Directors")  # "Item 10." on its own line
    # Part headings, a Part's preamble and the signatures belong to no Item.
    assert not doc.section_text("1A").endswith("PART II")
    assert "Part III" not in doc.section_text("8")
    assert "incorporated by reference from the proxy" not in doc.section_text("8")
    assert "Section 13 or 15(d)" not in doc.section_text("15")


def test_page_artifacts_are_dropped(doc: ParsedDocument) -> None:
    texts = [b.text for b in doc.blocks]
    assert not any("| 2024 Form 10-K |" in t for t in texts)
    assert "Table of Contents" not in texts
    assert not any(t.isdigit() for t in texts)


def test_statement_table(doc: ParsedDocument) -> None:
    (table,) = doc.tables.values()
    assert table.item == "8"
    assert table.scale == Decimal(1_000_000)
    assert table.caption is not None
    assert table.caption.startswith("(In millions")
    rows = {r[0]: r[1:] for r in table.rows}
    assert rows["Total net sales"] == ["$391,035", "$383,285"]
    assert rows["Other income/(expense), net"] == ["(269)", "(565)"]
    assert rows["Restructuring"] == ["\N{EM DASH}", "\N{EM DASH}"]
    assert rows["Diluted earnings per share"] == ["$6.08", "$6.13"]
    assert rows["Effective tax rate"] == ["24.1%", "14.7%"]
    assert table.fact_ids == [
        "sales24", "sales23", "products24", "other24", "restr24", "eps24", "comma", "nil"
    ]  # fmt: skip
    markdown = table.to_markdown()
    assert markdown.startswith(f"[Table {table.table_id}] (In millions")
    assert "| Products \\| hardware | 294,866 | 298,085 |" in markdown


def test_fact_values_apply_scale_sign_and_format(doc: ParsedDocument) -> None:
    sales = _fact(doc, "sales24")
    assert sales.value == Decimal(391035000000)
    assert sales.display == "391,035"
    assert sales.unit == "USD"
    assert (sales.period_start, sales.period_end) == (date(2023, 10, 1), date(2024, 9, 28))
    assert sales.table_id == "T1"
    assert sales.item == "8"
    assert not sales.hidden
    assert _fact(doc, "sales23").period_end == date(2023, 9, 30)
    assert _fact(doc, "other24").value == Decimal(-269000000)
    assert _fact(doc, "restr24").value == 0
    eps = _fact(doc, "eps24")
    assert eps.value == Decimal("6.08")
    assert eps.unit == "USD/shares"
    assert eps.decimals == "2"
    assert _fact(doc, "comma").value == Decimal("1234.5")
    assert _fact(doc, "nil").value is None
    assert _fact(doc, "products24").dimensions == {
        "srt:ProductOrServiceAxis": "us-gaap:ProductMember"
    }


def test_facts_in_running_text(doc: ParsedDocument) -> None:
    mda = _fact(doc, "mda-sales")
    assert mda.value == Decimal(391000000000)
    assert mda.item == "7"
    assert mda.table_id is None
    segments = _fact(doc, "segments")
    assert segments.value == 5
    assert segments.unit == "segment"  # undeclared unit ids pass through
    assert "increased 2% to $391.0 billion" in doc.section_text("7")


def test_section_text_renders_tables(doc: ParsedDocument) -> None:
    text = doc.section_text("8")
    assert text.startswith("Item 8. Financial Statements")
    assert "| Total net sales | $391,035 | $383,285 |" in text
    assert [b.kind for b in doc.section_blocks("8")].count("table") == 1


def test_explicit_form_overrides_dei() -> None:
    assert parse_document(ten_k(), form="10-K/A").form == "10-K/A"


def test_ten_q_parts() -> None:
    q = parse_document(ten_q(), form="10-Q")
    assert list(q.sections) == ["I-1", "I-2", "I-4", "II-1", "II-1A", "II-6"]
    assert "Quarterly MD&A." in q.section_text("I-2")
    assert "Quarterly risk factors." in q.section_text("II-1A")
    assert "Legal text." not in q.section_text("I-1")


def test_eight_k_items() -> None:
    k = parse_document(eight_k(), form="8-K")
    assert list(k.sections) == ["2.02", "9.01"]
    assert k.sections["2.02"].title == "Results of Operations and Financial Condition."
    # A two-column exhibit list has no numbers to tie out: it stays text.
    assert not k.tables
    assert "99.1 Press release" in k.section_text("9.01")


def test_f_pages_join_item_8() -> None:
    k = parse_document(ten_k_f_pages(), form="10-K")
    assert list(k.sections) == ["7", "8", "9A", "15", "16"]
    spans = k.sections["8"].spans
    assert len(spans) == 2
    auditor = spans[1][0]
    assert k.blocks[auditor].text.startswith("Report of Independent Registered")
    assert k.sections["16"].spans[-1][1] == auditor
    assert "None." in k.section_text("16")
    assert "We have audited" not in k.section_text("16")
    assert "We have audited" in k.section_text("8")
    (table,) = k.tables.values()
    assert table.item == "8"
    assert table.scale is None


def test_statements_printed_inside_a_later_item_join_item_8() -> None:
    """Item 8 points to a financial section that follows Item 14: its statements, from the
    auditor's report on, belong to Item 8, and Item 14 stops before them."""
    k = parse_document(ten_k_financial_section_inside_item_14(), form="10-K")
    assert list(k.sections) == ["7", "8", "9A", "14", "15", "16"]
    _pointer, statements = k.sections["8"].spans
    assert k.blocks[statements[0]].text.startswith("Report of Independent Registered")
    assert k.sections["14"].spans[-1][1] == statements[0]
    assert k.blocks[statements[1]].text.startswith("Item 15")  # up to the next Item
    (table,) = k.tables.values()
    assert table.item == "8"
    assert table.scale == Decimal(1_000_000)  # the units line opening the financial section


DECLARED_UNITS = b"""<html><body>
<p>Presentation of Amounts. All amounts are presented in millions of dollars, unless otherwise
specified. Certain prior period amounts have been reclassified.</p>
<p>Deere &amp; Company</p><p>STATEMENTS OF CONSOLIDATED INCOME</p>
<p>For the Years Ended October 27, 2024 and October 29, 2023</p>
<table><tr><td></td><td>2024</td><td>2023</td></tr>
<tr><td>Net sales and revenues</td><td>$51,716</td><td>$61,251</td></tr>
<tr><td>Net income</td><td>7,100</td><td>10,166</td></tr></table>
<p>Target Corporation</p><p>Consolidated Statements of Financial Position</p>
<table><tr><td>(millions, except footnotes)</td><td>February 2, 2019</td></tr>
<tr><td>Cash and cash equivalents</td><td>$1,556</td></tr>
<tr><td>Inventory</td><td>9,497</td></tr></table>
</body></html>"""


def test_units_stated_for_the_whole_document_or_in_a_header_cell() -> None:
    """Deere states its units once, for the whole document; Target in a header cell."""
    tables = parse_document(DECLARED_UNITS).tables
    assert tables["T1"].scale == Decimal(1_000_000)
    assert tables["T2"].scale == Decimal(1_000_000)
    assert tables["T1"].to_markdown().split("\n")[0].endswith("(in millions)")


def test_documents_without_items() -> None:
    pr = parse_document(press_release())
    assert pr.form is None
    assert pr.sections == {}
    (table,) = pr.tables.values()
    assert table.rows[1] == ["Net sales", "$94,930", "$89,498"]


def test_legacy_html() -> None:
    legacy = parse_document(LEGACY_HTML, form="10-K")
    assert list(legacy.sections) == ["1", "7"]
    assert "We make things & sell them." in legacy.section_text("1")
    assert "Sales rose. Costs fell." in legacy.section_text("7")


def test_markdown_of_empty_table() -> None:
    assert TableData(table_id="T9", rows=[]).to_markdown() == ""


NOTES = b"""<html><body>
<p>The following tables show the Company's financial statement details as of September 26, 2026
and September 27, 2025 (in millions):</p>
<div>Inventories</div>
<table><tr><td></td><td>2026</td><td>2025</td></tr>
<tr><td>Components</td><td>$10,447</td><td>$2,124</td></tr>
<tr><td>Finished goods</td><td>1,953</td><td>3,824</td></tr></table>
<div>Other Current Liabilities</div>
<table><tr><td></td><td>2026</td><td>2025</td></tr>
<tr><td>Income taxes payable</td><td>$5,287</td><td>$13,016</td></tr>
<tr><td>Other</td><td>51,034</td><td>49,000</td></tr></table>
<p>The Company repurchased 499 million shares for $90.7 billion during 2026, as reported in a
press release. The table below lists the shares bought each month and the average price paid,
both as printed: share counts are not scaled, and this paragraph names no units at its end.</p>
<table><tr><td></td><td>Shares</td><td>Price</td></tr>
<tr><td>October</td><td>12,345</td><td>$230.12</td></tr>
<tr><td>November</td><td>23,456</td><td>$231.45</td></tr></table>
</body></html>"""


def test_units_come_from_the_sentence_that_introduces_a_run_of_tables() -> None:
    """Notes often state units once ('... as follows (in millions):') above a heading and
    several tables. Reading them unscaled would make '$5,287' look like dollars."""
    tables = parse_document(NOTES).tables
    assert tables["T1"].scale == Decimal(1_000_000)  # the intro is two blocks up
    assert tables["T2"].scale == Decimal(1_000_000)  # shares the run's units
    assert tables["T3"].scale is None  # prose that names no units ends the run
    head = tables["T2"].to_markdown().split("\n")[0]
    assert head == "[Table T2] Other Current Liabilities (in millions)"
    assert tables["T3"].to_markdown().split("\n")[0] == "[Table T3]"


POSITIONED = b"""<html><body>
<div style="position:absolute;top:100px;left:10px">Net sales</div>
<div style="position:absolute;top:100px;left:300px">$</div>
<div style="position:absolute;top:100px;left:320px">19,857.2</div>
<div style="position:absolute;top:120px;left:10px">Cost of sales</div>
<div style="position:absolute;top:120px;left:320px">12,912.1</div>
<div style="position:absolute;top:140px;left:10px">Gross margin</div>
<div style="position:absolute;top:140px;left:320px">12,912.1</div>
<p>Plain paragraph one.</p><p>Plain paragraph two.</p>
</body></html>"""


def test_absolutely_positioned_cells_on_one_line_become_one_block() -> None:
    """Some filings (General Mills' 2022 10-K) lay tables out as absolutely positioned divs.
    Read one div per block, a repeated number looks like a page artifact and is dropped, and a
    row loses its figures. Divs sharing a `top` are one printed line."""
    texts = [b.text for b in parse_document(POSITIONED).blocks]
    assert texts == [
        "Net sales $ 19,857.2",
        "Cost of sales 12,912.1",
        "Gross margin 12,912.1",
        "Plain paragraph one.",
        "Plain paragraph two.",
    ]
