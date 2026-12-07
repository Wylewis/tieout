from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import TICKERS, TICKERS_URL, FakeSec, submissions
from tests.unit.filing_docs import eight_k, press_release, ten_k, ten_q
from tests.unit.test_edgar import INDEX_PAGE
from tieout.errors import NotFoundError
from tieout.filings.parse import parse_document
from tieout.filings.sections import PAGE_CHARS, SectionReader, paginate, resolve_item

ARCHIVE = "https://www.sec.gov/Archives/edgar/data/320193"
K24 = "0000320193-24-000123"
Q25 = "0000320193-25-000008"
E24 = "0000320193-24-000120"
Q_ITEMS = ["I-1", "I-2", "I-3", "I-4", "II-1", "II-1A", "II-6"]


@pytest.mark.parametrize(
    ("item", "form", "expected"),
    [
        ("Item 7", "10-K", "7"),
        ("7", "10-K", "7"),
        ("item 1a.", "10-K", "1A"),
        ("ITEM 7A", "10-K/A", "7A"),
        ("Part II Item 7", "10-K", "7"),
        ("MD&A", "10-K", "7"),
        ("Management\N{RIGHT SINGLE QUOTATION MARK}s Discussion and Analysis", "10-K", "7"),
        ("risk factors", "10-K", "1A"),
        ("Item 8", "10-K", "8"),
        ("md&a", "10-Q", "I-2"),
        ("risk factors", "10-Q", "II-1A"),
        ("Item 2", "10-Q", "I-2"),
        ("Item 1A", "10-Q", "II-1A"),
        ("Item 6", "10-Q", "II-6"),
        ("Part II, Item 1", "10-Q", "II-1"),
        ("part i item 4", "10-Q", "I-4"),
        ("I-2", "10-Q", "I-2"),  # keys as `available_items` returns them
        ("ii-1a", "10-Q", "II-1A"),
        ("2.02", "8-K", "2.02"),
        ("Item 9.01", "8-K", "9.01"),
    ],
)
def test_resolve_item(item: str, form: str, expected: str) -> None:
    assert resolve_item(item, form, Q_ITEMS) == expected


def test_resolve_item_rejects_nonsense() -> None:
    with pytest.raises(NotFoundError) as err:
        resolve_item("the part about money", "10-K", ["1", "7"])
    assert err.value.hints == ["Available items: 1, 7"]


def test_paginate_never_splits_a_block() -> None:
    doc = parse_document(ten_k(risk_paragraphs=20))
    blocks = [i for start, end in doc.sections["1A"].spans for i in range(start, end)]
    pages = paginate(doc, "1A", page_chars=2_000)
    assert len(pages) > 3
    assert [i for page in pages for i in page] == blocks
    for page in pages:
        size = sum(len(doc.render_block(doc.blocks[i])) + 2 for i in page)
        assert size <= 2_000 or len(page) == 1


def _sec() -> FakeSec:
    sec = FakeSec()
    sec.json(TICKERS_URL, TICKERS)
    sec.json(
        "https://data.sec.gov/submissions/CIK0000320193.json",
        submissions(
            320193,
            "Apple Inc.",
            [
                (Q25, "10-Q", "2025-01-31", "2024-12-28", "q.htm"),
                (K24, "10-K", "2024-11-01", "2024-09-28", "k.htm"),
                (E24, "8-K", "2024-10-31", "2024-10-31", "e.htm"),
            ],
        ),
    )
    sec.bytes(f"{ARCHIVE}/000032019324000123/k.htm", ten_k(risk_paragraphs=80))
    sec.bytes(f"{ARCHIVE}/000032019325000008/q.htm", ten_q())
    sec.bytes(f"{ARCHIVE}/000032019324000120/e.htm", eight_k())
    sec.bytes(f"{ARCHIVE}/000032019324000120/{E24}-index.htm", INDEX_PAGE)
    # INDEX_PAGE links its EX-99.1 relative to the filing folder.
    sec.bytes(f"{ARCHIVE}/000032019324000120/ex991.htm", press_release())
    return sec


@pytest.mark.anyio
async def test_get_section(tmp_path: Path) -> None:
    reader = SectionReader(_sec().api(tmp_path))
    page = await reader.get_section(f"320193:{K24}", "MD&A")
    assert page.item == "7"
    assert page.form == "10-K"
    assert page.company == "Apple Inc."
    assert (page.page, page.total_pages) == (1, 1)
    assert "Total net sales increased 2%" in page.text
    assert page.available_items == ["1", "1A", "7", "8", "10", "11", "12", "13", "14", "15"]
    assert page.source_url == f"{ARCHIVE}/000032019324000123/k.htm"

    statements = await reader.get_section(f"320193:{K24}", "Item 8")
    assert statements.table_ids == ["T1"]
    assert "| Total net sales | $391,035 | $383,285 |" in statements.text


@pytest.mark.anyio
async def test_long_sections_are_paginated(tmp_path: Path) -> None:
    reader = SectionReader(_sec().api(tmp_path))
    first = await reader.get_section(f"320193:{K24}", "1A")
    assert first.total_pages >= 2
    assert len(first.text) <= PAGE_CHARS
    last = await reader.get_section(f"320193:{K24}", "1A", page=first.total_pages)
    assert last.text != first.text
    with pytest.raises(NotFoundError, match="out of range"):
        await reader.get_section(f"320193:{K24}", "1A", page=first.total_pages + 1)


@pytest.mark.anyio
async def test_documents_are_parsed_once(tmp_path: Path) -> None:
    sec = _sec()
    reader = SectionReader(sec.api(tmp_path))
    await reader.get_section(f"320193:{K24}", "7")
    before = len(sec.requests)
    await reader.get_section(f"320193:{K24}", "8")
    assert len(sec.requests) == before


@pytest.mark.anyio
async def test_ten_q_and_eight_k(tmp_path: Path) -> None:
    reader = SectionReader(_sec().api(tmp_path))
    q = await reader.get_section(f"320193:{Q25}", "Risk Factors")
    assert q.item == "II-1A"
    assert "Quarterly risk factors." in q.text
    k = await reader.get_section(f"320193:{E24}", "Item 2.02")
    assert k.item == "2.02"
    assert "press release" in k.text


@pytest.mark.anyio
async def test_exhibits(tmp_path: Path) -> None:
    reader = SectionReader(_sec().api(tmp_path))
    ex = await reader.get_section(f"320193:{E24}", "EX-99.1")
    assert ex.item == "EX-99.1"
    assert ex.title == "EXHIBIT 99.1"
    assert ex.source_url.endswith("/000032019324000120/ex991.htm")
    assert "| Net sales | $94,930 | $89,498 |" in ex.text
    with pytest.raises(NotFoundError) as err:
        await reader.get_section(f"320193:{E24}", "exhibit 99.2")
    assert err.value.hints == ["Exhibits in this filing: EX-99.1"]


@pytest.mark.anyio
async def test_missing_item_lists_available(tmp_path: Path) -> None:
    reader = SectionReader(_sec().api(tmp_path))
    with pytest.raises(NotFoundError) as err:
        await reader.get_section(f"320193:{K24}", "Item 9A")
    assert err.value.hints == ["Available items: 1, 1A, 7, 8, 10, 11, 12, 13, 14, 15"]
    with pytest.raises(NotFoundError):
        await reader.get_section("320193:0000320193-99-000001", "7")
