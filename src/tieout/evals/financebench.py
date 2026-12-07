"""FinanceBench (Islam et al. 2023): 150 open questions about public-company filings.

The dataset is CC BY-NC 4.0, so it is downloaded at run time into the cache and never committed;
reports in this repository quote only aggregate numbers and question ids. The download is pinned
to one revision of the Hugging Face dataset, so every run reads the same rows.

FinanceBench ships PDFs from company sites. TieOut reads EDGAR, so each document is mapped to its
EDGAR filing (`evals/data/financebench_filings.csv`, built by `scripts/build_financebench_map.py`)
by CIK, form and the period it covers.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel

REVISION = "e04404e3a97f69f79c14d42f24981a1c9c3bcd18"
DATA_URL = (
    "https://huggingface.co/datasets/PatronusAI/financebench/resolve/"
    f"{REVISION}/financebench_merged.jsonl"
)
MAP_PATH = Path("evals/data/financebench_filings.csv")

# EDGAR registrant of each FinanceBench company. CIKs, not tickers: Activision Blizzard and Foot
# Locker were acquired and delisted, and Block changed its ticker, but the filings stay on EDGAR.
COMPANY_CIKS = {
    "3M": 66740,
    "AES Corporation": 874761,
    "AMD": 2488,
    "Activision Blizzard": 718877,
    "Adobe": 796343,
    "Amazon": 1018724,
    "Amcor": 1748790,
    "American Express": 4962,
    "American Water Works": 1410636,
    "Best Buy": 764478,
    "Block": 1512673,
    "Boeing": 12927,
    "CVS Health": 64803,
    "Coca-Cola": 21344,
    "Corning": 24741,
    "Costco": 909832,
    "Foot Locker": 850209,
    "General Mills": 40704,
    "JPMorgan": 19617,
    "Johnson & Johnson": 200406,
    "Kraft Heinz": 1637459,
    "Lockheed Martin": 936468,
    "MGM Resorts": 789570,
    "Microsoft": 789019,
    "Netflix": 1065280,
    "Nike": 320187,
    "Paypal": 1633917,
    "PepsiCo": 77476,
    "Pfizer": 78003,
    "Ulta Beauty": 1403568,
    "Verizon": 732712,
    "Walmart": 104169,
}

DocType = Literal["10k", "10q", "8k", "Earnings"]
_QUARTER_RE = re.compile(r"_(\d{4})Q([1-4])_", re.I)


class Evidence(BaseModel):
    doc_name: str
    evidence_text: str
    evidence_page_num: int  # 0-indexed page of the PDF


class FinanceBenchItem(BaseModel):
    financebench_id: str
    company: str
    doc_name: str
    doc_type: DocType
    doc_period: int
    question_type: str
    question_reasoning: str | None
    question: str
    answer: str
    justification: str | None
    evidence: list[Evidence]

    @property
    def quarter(self) -> int | None:
        """2 for '3M_2023Q2_10Q'; None for annual documents."""
        m = _QUARTER_RE.search(f"{self.doc_name}_")
        return int(m.group(2)) if m else None


def dataset_path(cache_dir: Path) -> Path:
    return cache_dir / "datasets" / "financebench" / f"{REVISION}.jsonl"


def load(cache_dir: Path) -> list[FinanceBenchItem]:
    """The 150 open questions, downloaded once into `cache_dir`."""
    path = dataset_path(cache_dir)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        response = httpx.get(DATA_URL, follow_redirects=True, timeout=60)
        response.raise_for_status()
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(response.content)
        tmp.replace(path)
    with path.open(encoding="utf-8") as f:
        return [FinanceBenchItem.model_validate(json.loads(line)) for line in f if line.strip()]


class FilingMapping(BaseModel):
    doc_name: str
    company: str
    cik: int
    form: str
    doc_period: int
    quarter: int | None
    filing_id: str | None  # None: no EDGAR filing found (see note)
    report_date: str | None
    filed: str | None
    how: str  # which rule found the filing
    note: str = ""


MAP_FIELDS = list(FilingMapping.model_fields)


def read_mappings(path: Path = MAP_PATH) -> dict[str, FilingMapping]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    out: dict[str, FilingMapping] = {}
    for row in rows:
        cleaned: dict[str, object] = {k: (v if v != "" else None) for k, v in row.items()}
        cleaned["note"] = row.get("note", "")
        out[row["doc_name"]] = FilingMapping.model_validate(cleaned)
    return out


def write_mappings(mappings: list[FilingMapping], path: Path = MAP_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MAP_FIELDS, lineterminator="\n")
        writer.writeheader()
        for m in sorted(mappings, key=lambda m: m.doc_name):
            writer.writerow({k: "" if v is None else v for k, v in m.model_dump().items()})
