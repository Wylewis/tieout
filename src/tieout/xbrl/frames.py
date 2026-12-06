"""get_frame: one concept for one calendar period across every company that reported it.

SEC frames are calendar-aligned (CY2024 = an annual period of 365 ± 30 days that best fits the
calendar year), so they suit cross-company comparisons but not "Apple's fiscal 2024". For a
single company's fiscal periods, use get_xbrl_fact.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from tieout.errors import NotFoundError, SecNotFoundError
from tieout.sec.edgar import CompanyIndex, EdgarApi
from tieout.sec.models import DATA_API, Frame
from tieout.sec.successions import succession_hints
from tieout.xbrl.concepts import resolve_concepts

_FRAME_RE = re.compile(r"^(?:cy)?(\d{4})(?:\s*q([1-4])(i)?)?$", re.I)


def parse_frame_period(text: str) -> str:
    """'2024' / 'CY2024' → CY2024; '2024Q1' → CY2024Q1; 'CY2024Q4I' or '2024-12-31' → CY2024Q4I."""
    norm = text.strip().replace(" ", "")
    m = _FRAME_RE.match(norm)
    if m:
        year, quarter, instant = m.groups()
        if quarter is None:
            return f"CY{year}"
        return f"CY{year}Q{quarter}{'I' if instant else ''}"
    try:
        day = date.fromisoformat(norm)
    except ValueError:
        msg = f"unrecognized frame period {text!r}: use CY2024, CY2024Q1 or CY2024Q4I"
        raise ValueError(msg) from None
    return f"CY{day.year}Q{(day.month - 1) // 3 + 1}I"


def unit_path(unit: str) -> str:
    return unit.strip().replace("/", "-per-")


class FrameEntry(BaseModel):
    ticker: str | None
    cik: int
    entity_name: str
    concept: str
    value: Decimal
    start: date | None
    end: date
    accn: str


class FrameResult(BaseModel):
    found: bool
    requested_concept: str
    period: str
    unit: str
    companies_reporting: int
    rows: list[FrameEntry]
    source_urls: list[str]
    message: str | None = None
    hints: list[str] = []


async def _fetch(api: EdgarApi, qname: str, unit: str, period: str) -> tuple[Frame | None, str]:
    taxonomy, tag = qname.split(":", 1)
    url = f"{DATA_API}/api/xbrl/frames/{taxonomy}/{tag}/{unit_path(unit)}/{period}.json"
    try:
        return await api.frame(taxonomy, tag, unit_path(unit), period), url
    except SecNotFoundError:
        return None, url


def _only(
    tickers: list[str], best: dict[int, FrameEntry], index: CompanyIndex, ccp: str
) -> tuple[list[FrameEntry], list[str]]:
    """Keep the requested companies (tickers or CIKs); explain the ones without a value."""
    hints: list[str] = []
    wanted: dict[int, str] = {}
    for t in tickers:
        key = t.strip().upper().removeprefix("CIK")
        try:
            wanted[int(key) if key.isdigit() else index.resolve(t).cik] = t
        except NotFoundError:
            hints.append(f"Unknown ticker {t!r}.")
    missing = {cik: t for cik, t in wanted.items() if cik not in best}
    if missing:
        names = ", ".join(missing.values())
        hints.append(f"No {ccp} value for: {names} (check the period or concept).")
        hints.extend(h for cik in missing for h in succession_hints(cik))
    return [best[cik] for cik in wanted if cik in best], hints


async def get_frame(
    api: EdgarApi,
    concept: str,
    period: str,
    *,
    unit: str | None = None,
    tickers: list[str] | None = None,
    limit: int = 20,
) -> FrameResult:
    candidates, default_unit = resolve_concepts(concept)
    chosen_unit = unit or default_unit or "USD"
    ccp = parse_frame_period(period)

    frames: list[tuple[str, Frame]] = []
    urls: list[str] = []
    for qname in candidates:
        frame, url = await _fetch(api, qname, chosen_unit, ccp)
        if frame is None and not ccp.endswith("I"):
            # Balance-sheet concepts only exist as instants: retry at the period's end.
            instant = f"{ccp}Q4I" if "Q" not in ccp else f"{ccp}I"
            frame, url = await _fetch(api, qname, chosen_unit, instant)
            if frame is not None:
                ccp = instant
        if frame is not None:
            frames.append((qname, frame))
            urls.append(url)

    # Merge: per company, the highest-priority concept wins.
    best: dict[int, FrameEntry] = {}
    index = await api.companies()
    for qname, frame in frames:
        for row in frame.data:
            if row.cik in best:
                continue
            company = index.by_cik(row.cik)
            best[row.cik] = FrameEntry(
                ticker=company.ticker if company else None,
                cik=row.cik,
                entity_name=row.entity_name,
                concept=qname,
                value=row.val,
                start=row.start,
                end=row.end,
                accn=row.accn,
            )

    hints: list[str] = []
    rows = list(best.values())
    if tickers:
        rows, hints = _only(tickers, best, index, ccp)
    rows.sort(key=lambda r: r.value, reverse=True)
    if rows:
        hints.append(
            "SEC picks one value per company for a frame, sometimes from a proxy statement "
            "(DEF 14A) that rounds it: confirm a figure with get_xbrl_fact before citing it."
        )

    message = None
    if not frames:
        message = f"No frame for {', '.join(candidates)} in {unit_path(chosen_unit)} for {ccp}."
    return FrameResult(
        found=bool(rows),
        requested_concept=concept,
        period=ccp,
        unit=chosen_unit,
        companies_reporting=len(best),
        rows=rows[:limit],
        source_urls=urls,
        message=message,
        hints=hints,
    )
