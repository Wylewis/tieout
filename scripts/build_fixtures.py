"""Build the offline SEC fixtures used by the integration tests.

Runs the same tool calls the integration tests make against the real SEC (needs SEC_USER_AGENT
in .env), recording every response, 404s included, in a staging cache. The big JSON responses are
then trimmed to the fixture companies and concepts, and everything is written to
tests/fixtures/sec in the runtime cache layout. Tests read that folder with offline=True: no
network, no User-Agent, same code path as production.

SEC EDGAR data is public domain (U.S. government work), so committing it is fine.

    uv run python scripts/build_fixtures.py
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import shutil
from pathlib import Path
from typing import Any

from tieout.config import Settings
from tieout.errors import NotFoundError
from tieout.filings.search import search_filings
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.cache import CacheMeta, DiskCache
from tieout.sec.client import SecClient
from tieout.sec.edgar import TICKERS_URL, EdgarApi
from tieout.xbrl.concepts import METRICS
from tieout.xbrl.facts import get_xbrl_fact
from tieout.xbrl.frames import get_frame

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "sec"
STAGING = ROOT / ".cache" / "fixtures-staging"

# Ten companies across sectors and fiscal calendars (Apple: September; Microsoft: June;
# Walmart and Target: late January; the rest: December).
TICKERS = ("AAPL", "MSFT", "WMT", "TGT", "KO", "JPM", "NVDA", "XOM", "JNJ", "AMZN")
# Since 2026-07-01 XOM is ExxonMobil Holdings Corp (new CIK, no history before 2025); the
# earlier filings stay under Exxon Mobil Corp, which no longer has a ticker.
COMPANIES = (*TICKERS, "34088")
FACT_METRICS = ("revenue", "net_income", "total_assets", "eps_diluted", "operating_cash_flow")
FACT_PERIODS = ("FY2023", "FY2024")
FRAME_QUERIES = (("revenue", "2024"), ("net_income", "2024"), ("total_assets", "2024"))
# Primary documents the parser is checked against: (ticker, form, item to open).
DOCUMENTS = (
    ("AAPL", "10-K", "7"),
    ("AAPL", "10-Q", "I-2"),
    ("MSFT", "10-Q", "I-2"),
    ("KO", "10-K", "7"),
    ("WMT", "10-K", "7"),
)
SUBMISSION_FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A"}
SUBMISSIONS_SINCE = "2019-01-01"
KEEP_CONCEPTS = {qname for m in METRICS for qname in m.candidates} | {
    "dei:EntityCommonStockSharesOutstanding",
    "dei:EntityPublicFloat",
}


async def record(api: EdgarApi) -> list[str]:
    """Make the calls the integration tests make. Returns notes for the build log."""
    notes: list[str] = []
    for ticker in COMPANIES:
        await search_filings(api, ticker)
        for metric in FACT_METRICS:
            for period in FACT_PERIODS:
                result = await get_xbrl_fact(api, ticker, metric, period)
                if not result.found:
                    notes.append(f"{ticker} {metric} {period}: not found ({result.message})")
    for concept, period in FRAME_QUERIES:
        await get_frame(api, concept, period)

    reader = SectionReader(api)
    for ticker, form, item in DOCUMENTS:
        latest = (await search_filings(api, ticker, form, limit=1)).filings[0]
        page = await reader.get_section(latest.filing_id, item)
        notes.append(f"{ticker} {form} {latest.filing_id}: item {page.item}, {page.total_pages} p.")

    # search_filing indexes the primary document and any Exhibit 13, found in the filing index.
    searcher = FilingSearcher(reader, mode="bm25")
    annual = (await search_filings(api, "AAPL", "10-K", limit=1)).filings[0]
    await searcher.search(annual.filing_id, "net sales by reportable segment")

    # The latest Apple earnings 8-K (Item 2.02) and its press release exhibit.
    eight_ks = await search_filings(api, "AAPL", "8-K", limit=40)
    earnings = next(f for f in eight_ks.filings if f.items and "2.02" in f.items)
    await reader.get_section(earnings.filing_id, "2.02")
    try:
        await reader.get_section(earnings.filing_id, "EX-99.1")
    except NotFoundError as err:
        notes.append(f"AAPL 8-K {earnings.filing_id}: no EX-99.1 ({err})")
    notes.append(f"AAPL 8-K {earnings.filing_id}: earnings release")
    return notes


# ---------------------------------------------------------------------------------------------
# Trimming. JSON is re-serialized with every number written exactly as SEC wrote it.
# ---------------------------------------------------------------------------------------------

_DEC = "__tieout_exact_number__:"  # sentinel that does not occur in SEC data


def _loads(body: bytes) -> Any:
    return json.loads(body, parse_float=lambda s: f"{_DEC}{s}")


def _dumps(obj: Any) -> bytes:
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return re.sub(rf'"{_DEC}([^"]+)"', r"\1", text).encode()


def trim_tickers(raw: Any, ciks: set[int]) -> Any:
    i_cik = raw["fields"].index("cik")
    return {**raw, "data": [row for row in raw["data"] if int(row[i_cik]) in ciks]}


def trim_filing_table(table: dict[str, Any]) -> dict[str, Any]:
    """Keep the supported forms filed since SUBMISSIONS_SINCE, in SEC's column layout."""
    keep = [
        i
        for i, (form, filed) in enumerate(zip(table["form"], table["filingDate"], strict=True))
        if form in SUBMISSION_FORMS and filed >= SUBMISSIONS_SINCE
    ]
    n = len(table["accessionNumber"])
    return {
        name: [values[i] for i in keep] if isinstance(values, list) and len(values) == n else values
        for name, values in table.items()
    }


def trim_submissions(raw: Any) -> Any:
    """Main file: trim `recent`, keep the list of older pages. Older page: trim its table."""
    if "filings" not in raw:
        return trim_filing_table(raw)
    filings = {**raw["filings"], "recent": trim_filing_table(raw["filings"]["recent"])}
    return {**raw, "filings": filings}


def trim_company_facts(raw: Any) -> Any:
    facts = {
        taxonomy: {
            tag: concept
            for tag, concept in concepts.items()
            if f"{taxonomy}:{tag}" in KEEP_CONCEPTS
        }
        for taxonomy, concepts in raw["facts"].items()
    }
    return {**raw, "facts": {t: c for t, c in facts.items() if c}}


def trim_frame(raw: Any, ciks: set[int]) -> Any:
    rows = [row for row in raw["data"] if int(row["cik"]) in ciks]
    return {**raw, "pts": len(rows), "data": rows}


def trim(url: str, body: bytes, ciks: set[int]) -> bytes:
    if url == TICKERS_URL:
        return _dumps(trim_tickers(_loads(body), ciks))
    if "/submissions/CIK" in url:
        return _dumps(trim_submissions(_loads(body)))
    if "/api/xbrl/companyfacts/" in url:
        return _dumps(trim_company_facts(_loads(body)))
    if "/api/xbrl/frames/" in url:
        return _dumps(trim_frame(_loads(body), ciks))
    return body


def staged_entries(root: Path) -> list[tuple[CacheMeta, bytes]]:
    entries = []
    for meta_path in sorted(root.rglob("*.json")):
        meta = CacheMeta.model_validate_json(meta_path.read_bytes())
        body = gzip.decompress(meta_path.with_suffix(".gz").read_bytes())
        entries.append((meta, body))
    return entries


async def main() -> None:
    shutil.rmtree(STAGING, ignore_errors=True)
    settings = Settings(cache_dir=STAGING)
    settings.require_user_agent()  # fail fast with the setup hint

    async with SecClient(settings) as client:
        api = EdgarApi(client)
        notes = await record(api)
        ciks = {(await api.resolve(t)).cik for t in COMPANIES}
        requests = client.network_requests

    shutil.rmtree(OUT, ignore_errors=True)
    out = DiskCache(OUT)
    total = 0
    rows = []
    for meta, body in staged_entries(STAGING):
        trimmed = trim(meta.url, body, ciks) if meta.status == 200 else body
        out.put(meta.url, trimmed, status=meta.status, content_type=meta.content_type)
        size = len(gzip.compress(trimmed, mtime=0))
        total += size
        rows.append((size, meta.status, meta.url))

    for size, status, url in sorted(rows, reverse=True):
        print(f"{size / 1024:8.1f} KiB  {status}  {url}")
    print(f"\n{len(rows)} responses from {requests} SEC requests; {total / 1024:.0f} KiB gzipped")
    print("\n".join(f"- {note}" for note in notes))
    if total > 4 * 1024 * 1024:
        print("warning: fixtures exceed 4 MiB; consider fewer documents")


if __name__ == "__main__":
    asyncio.run(main())
