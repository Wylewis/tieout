"""The fixture builder rewrites SEC JSON: numbers must survive byte for byte."""

from __future__ import annotations

import importlib.util
import json
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

from tests.helpers import TICKERS, filing_rows


@pytest.fixture(scope="module")
def builder() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "build_fixtures.py"
    spec = importlib.util.spec_from_file_location("build_fixtures", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_numbers_round_trip_exactly(builder: ModuleType) -> None:
    raw = b'{"a":6.08,"b":1.0E-5,"c":391035000000,"d":"6.08","e":[0.1,-2.50]}'
    out = builder._dumps(builder._loads(raw))
    assert out == b'{"a":6.08,"b":1.0E-5,"c":391035000000,"d":"6.08","e":[0.1,-2.50]}'
    assert json.loads(out, parse_float=Decimal)["e"][1] == Decimal("-2.50")


def test_trim_tickers(builder: ModuleType) -> None:
    trimmed = builder.trim_tickers(TICKERS, {1067983})
    assert [row[2] for row in trimmed["data"]] == ["BRK-B", "BRK-A"]
    assert trimmed["fields"] == TICKERS["fields"]


def test_trim_submissions(builder: ModuleType) -> None:
    recent = filing_rows(
        [
            ("a1", "10-K", "2024-11-01", "2024-09-28", "k.htm"),
            ("a2", "4", "2024-10-01", None, "f4.xml"),
            ("a3", "8-K", "2024-10-31", "2024-10-31", "e.htm"),
            ("a4", "10-K", "2018-11-05", "2018-09-29", "old.htm"),
        ]
    )
    pages = [{"name": "page.json", "filingFrom": "2015-01-01", "filingTo": "2019-12-31"}]
    raw = {"name": "X", "filings": {"recent": recent, "files": pages}}
    trimmed = builder.trim_submissions(raw)
    assert trimmed["filings"]["files"] == pages  # the page list stays: lookups may need it
    kept = trimmed["filings"]["recent"]
    assert kept["accessionNumber"] == ["a1", "a3"]
    assert kept["items"] == ["", "2.02,9.01"]
    assert trimmed["name"] == "X"
    # An older page has the same columns at the top level.
    page = builder.trim_submissions(recent)
    assert page["accessionNumber"] == ["a1", "a3"]


def test_trim_company_facts(builder: ModuleType) -> None:
    raw = {
        "cik": 1,
        "facts": {
            "us-gaap": {"Revenues": {"units": {}}, "Goodwill": {"units": {}}},
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {}}},
            "srt": {"Other": {"units": {}}},
        },
    }
    trimmed = builder.trim_company_facts(raw)
    assert trimmed["facts"] == {
        "us-gaap": {"Revenues": {"units": {}}},
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {}}},
    }


def test_trim_frame_and_dispatch(builder: ModuleType) -> None:
    raw = {"pts": 3, "data": [{"cik": 1, "val": 1}, {"cik": 2, "val": 2}, {"cik": 3, "val": 3}]}
    assert builder.trim_frame(raw, {1, 3}) == {
        "pts": 2,
        "data": [{"cik": 1, "val": 1}, {"cik": 3, "val": 3}],
    }
    doc = b"<html>untouched</html>"
    assert builder.trim("https://www.sec.gov/Archives/edgar/data/1/x.htm", doc, {1}) == doc
    frame_url = "https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/CY2024Q4I.json"
    assert json.loads(builder.trim(frame_url, json.dumps(raw).encode(), {2}))["pts"] == 1
