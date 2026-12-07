"""Test doubles: a fake SEC served through httpx.MockTransport, so tests run the real client."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from tieout.config import Settings
from tieout.sec.cache import DiskCache
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.sec.ratelimit import RateLimiter

TEST_UA = "TieOutTests/0.1 tests@example.com"


async def no_sleep(_: float) -> None:
    return None


class FakeSec:
    """Maps exact URLs to responses and records every request."""

    def __init__(self) -> None:
        self.routes: dict[str, httpx.Response | Callable[[httpx.Request], httpx.Response]] = {}
        self.requests: list[httpx.Request] = []

    def json(self, url: str, body: Any) -> None:
        self.routes[url] = httpx.Response(200, content=json.dumps(body).encode())

    def bytes(self, url: str, body: bytes) -> None:
        self.routes[url] = httpx.Response(200, content=body)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        route = self.routes.get(str(request.url))
        if route is None:
            return httpx.Response(404, content=b"not found")
        return route(request) if callable(route) else route

    def client(self, cache_dir: Path, **settings: Any) -> SecClient:
        cfg = Settings(_env_file=None, sec_user_agent=TEST_UA, cache_dir=cache_dir, **settings)
        return SecClient(
            cfg,
            cache=DiskCache(cache_dir),
            transport=httpx.MockTransport(self.handler),
            limiter=RateLimiter(10_000),
            sleep=no_sleep,
        )

    def api(self, cache_dir: Path) -> EdgarApi:
        return EdgarApi(self.client(cache_dir))


def fact(
    end: str,
    val: int | str,
    *,
    start: str | None = None,
    accn: str = "0000000001-24-000001",
    fy: int | None = 2024,
    fp: str | None = "FY",
    form: str = "10-K",
    filed: str = "2024-11-01",
) -> dict[str, Any]:
    """One companyfacts entry in SEC's raw JSON shape."""
    row: dict[str, Any] = {
        "end": end,
        "val": val,
        "accn": accn,
        "fy": fy,
        "fp": fp,
        "form": form,
        "filed": filed,
    }
    if start is not None:
        row["start"] = start
    return row


def company_facts(cik: int, name: str, concepts: dict[str, dict[str, list[dict[str, Any]]]]) -> Any:
    """{'us-gaap:Revenues': {'USD': [fact, ...]}} → raw companyfacts JSON."""
    facts: dict[str, dict[str, Any]] = {}
    for qname, units in concepts.items():
        taxonomy, tag = qname.split(":")
        facts.setdefault(taxonomy, {})[tag] = {"label": tag, "description": tag, "units": units}
    return {"cik": cik, "entityName": name, "facts": facts}


TICKERS = {
    "fields": ["cik", "name", "ticker", "exchange"],
    "data": [
        [320193, "Apple Inc.", "AAPL", "Nasdaq"],
        [104169, "Walmart Inc.", "WMT", "NYSE"],
        [1067983, "Berkshire Hathaway Inc.", "BRK-B", "NYSE"],
        [1067983, "Berkshire Hathaway Inc.", "BRK-A", "NYSE"],
    ],
}
TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"


def filing_rows(rows: list[tuple[str, str, str, str | None, str]]) -> dict[str, list[Any]]:
    """[(accession, form, filed, report_date, primary_doc)] → SEC's parallel column arrays."""
    return {
        "accessionNumber": [r[0] for r in rows],
        "form": [r[1] for r in rows],
        "filingDate": [r[2] for r in rows],
        "reportDate": [r[3] or "" for r in rows],
        "primaryDocument": [r[4] for r in rows],
        "primaryDocDescription": [r[1] for r in rows],
        "items": ["2.02,9.01" if r[1] == "8-K" else "" for r in rows],
        "isXBRL": [1 for _ in rows],
        "isInlineXBRL": [1 for _ in rows],
    }


def submissions(
    cik: int,
    name: str,
    recent: list[tuple[str, str, str, str | None, str]],
    *,
    files: list[tuple[str, str, str]] | None = None,
    fiscal_year_end: str = "0928",
) -> dict[str, Any]:
    """Raw submissions JSON; `files` lists older pages as (name, filingFrom, filingTo)."""
    return {
        "cik": str(cik),
        "name": name,
        "tickers": ["AAPL"] if cik == 320193 else [],
        "fiscalYearEnd": fiscal_year_end,
        "filings": {
            "recent": filing_rows(recent),
            "files": [
                {"name": name, "filingCount": 1, "filingFrom": start, "filingTo": end}
                for name, start, end in files or []
            ],
        },
    }


def frame_json(
    tag: str, ccp: str, rows: list[tuple[int, str, str | None, str, int | str]], *, uom: str = "USD"
) -> dict[str, Any]:
    """[(cik, entity, start, end, val)] → raw frames JSON."""
    return {
        "taxonomy": "us-gaap",
        "tag": tag,
        "ccp": ccp,
        "uom": uom,
        "label": tag,
        "description": tag,
        "pts": len(rows),
        "data": [
            {
                "accn": f"{cik:010d}-25-000001",
                "cik": cik,
                "entityName": entity,
                "loc": "US-CA",
                **({"start": start} if start else {}),
                "end": end,
                "val": val,
            }
            for cik, entity, start, end, val in rows
        ],
    }
