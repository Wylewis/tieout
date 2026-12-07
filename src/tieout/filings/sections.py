"""get_section: one Item of a filing as readable text, paginated to keep tool outputs small."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel

from tieout.errors import NotFoundError
from tieout.filings.parse import ParsedDocument, Section, parse_document
from tieout.sec.edgar import EdgarApi, parse_filing_id
from tieout.sec.models import Filing

PAGE_CHARS = 24_000  # ~6k tokens: keeps every tool result far below model/tool output limits

ALIASES_10K = {
    "business": "1", "risk factors": "1A", "unresolved staff comments": "1B",
    "cybersecurity": "1C", "properties": "2", "legal proceedings": "3",
    "mine safety disclosures": "4", "market for registrant's common equity": "5", "market": "5",
    "selected financial data": "6", "md&a": "7", "mda": "7",
    "management's discussion and analysis": "7", "management discussion": "7",
    "market risk": "7A", "quantitative and qualitative disclosures about market risk": "7A",
    "financial statements": "8", "financial statements and supplementary data": "8",
    "changes in and disagreements with accountants": "9", "controls and procedures": "9A",
    "other information": "9B", "executive compensation": "11", "exhibits": "15",
}  # fmt: skip
ALIASES_10Q = {
    "financial statements": "I-1", "md&a": "I-2", "mda": "I-2",
    "management's discussion and analysis": "I-2", "management discussion": "I-2",
    "market risk": "I-3", "controls and procedures": "I-4", "legal proceedings": "II-1",
    "risk factors": "II-1A", "unregistered sales of equity securities": "II-2",
    "defaults upon senior securities": "II-3", "mine safety disclosures": "II-4",
    "other information": "II-5", "exhibits": "II-6",
}  # fmt: skip

_ITEM_ARG_RE = re.compile(
    r"^(?:part\s+(?P<part>iv|i{1,3})[\s,.\-]*)?(?:item\s*)?(?P<num>\d{1,2})(?P<letter>[a-d])?\.?$",
    re.I,
)
_ITEM_8K_ARG_RE = re.compile(r"^(?:item\s*)?(?P<num>\d\.\d{2})$", re.I)
_EXHIBIT_RE = re.compile(r"^(?:ex(?:hibit)?)[\s\-]*(?P<num>\d+(?:\.\d+)?)$", re.I)


def resolve_item(item: str, form: str, available: list[str]) -> str:
    """Map 'Item 7', '7', 'MD&A', 'Part II Item 1A' … to a section key for this form."""
    if item.strip().upper() in available:  # a key exactly as `available_items` lists it
        return item.strip().upper()
    text = " ".join(item.strip().lower().replace("\N{RIGHT SINGLE QUOTATION MARK}", "'").split())
    is_10q = form.startswith("10-Q")
    alias = (ALIASES_10Q if is_10q else ALIASES_10K).get(text.removeprefix("item ").strip())
    if alias:
        return alias
    if form.startswith("8-K"):
        m8 = _ITEM_8K_ARG_RE.match(text)
        if m8:
            return m8.group("num")
    m = _ITEM_ARG_RE.match(text)
    if not m:
        msg = f"cannot read item {item!r} for a {form}"
        raise NotFoundError(msg, hints=[f"Available items: {', '.join(available)}"])
    number = f"{int(m.group('num'))}{(m.group('letter') or '').upper()}"
    if not is_10q:
        return number
    part = (m.group("part") or "").upper()
    if part:
        return f"{part}-{number}"
    # "Item 2" in a 10-Q: Part I if it exists there, else Part II.
    return f"I-{number}" if f"I-{number}" in available else f"II-{number}"


class SectionPage(BaseModel):
    filing_id: str
    form: str
    company: str | None
    item: str
    title: str
    page: int
    total_pages: int
    text: str
    table_ids: list[str]
    source_url: str
    available_items: list[str]


def paginate(doc: ParsedDocument, key: str, page_chars: int = PAGE_CHARS) -> list[list[int]]:
    """Group a section's blocks into pages without splitting a block (or a table)."""
    pages: list[list[int]] = [[]]
    size = 0
    indexes = [i for start, end in doc.sections[key].spans for i in range(start, end)]
    for i in indexes:
        length = len(doc.render_block(doc.blocks[i])) + 2
        if pages[-1] and size + length > page_chars:
            pages.append([])
            size = 0
        pages[-1].append(i)
        size += length
    return pages


@dataclass(frozen=True)
class Located:
    """A filing document resolved for reading: `key` is the section (None: the whole document)."""

    filing: Filing
    doc: ParsedDocument
    key: str | None
    url: str
    label: str | None = None  # how to name the section to a reader ("EX-99.1")

    def block_indexes(self) -> list[int]:
        if self.key is None:
            return list(range(len(self.doc.blocks)))
        return [i for start, end in self.doc.sections[self.key].spans for i in range(start, end)]


class SectionReader:
    """Fetches, parses (once per document) and serves filing sections."""

    def __init__(self, api: EdgarApi) -> None:
        self.api = api
        self._parsed: dict[str, ParsedDocument] = {}

    async def document(self, filing: Filing, url: str | None = None) -> ParsedDocument:
        target = url or filing.primary_doc_url
        if target not in self._parsed:
            raw = await self.api.document(target)
            form = filing.form if url is None else None
            self._parsed[target] = parse_document(raw, form=form)
        return self._parsed[target]

    async def locate(self, filing_id: str, item: str | None = None) -> Located:
        """The parsed document behind a filing, or one of its exhibits, and the section to read.

        `item` names an Item ('7', 'MD&A', 'Part II Item 1A', '2.02') or an exhibit ('EX-99.1');
        None means the whole primary document.
        """
        cik, accession = parse_filing_id(filing_id)
        filing = await self.api.filing(cik, accession)
        exhibit = _EXHIBIT_RE.match(item.strip()) if item else None
        if exhibit:
            return await self._exhibit(filing, f"EX-{exhibit.group('num')}")
        doc = await self.document(filing)
        if item is None:
            return Located(filing=filing, doc=doc, key=None, url=filing.primary_doc_url)
        available = list(doc.sections)
        key = resolve_item(item, filing.form, available)
        if key not in doc.sections:
            msg = f"item {item!r} ({key}) not found in {filing.form} {filing_id}"
            raise NotFoundError(msg, hints=[f"Available items: {', '.join(available) or 'none'}"])
        return Located(filing=filing, doc=doc, key=key, url=filing.primary_doc_url)

    async def get_section(self, filing_id: str, item: str, page: int = 1) -> SectionPage:
        located = await self.locate(filing_id, item)
        assert located.key is not None  # noqa: S101 - locate returns a key whenever item is given
        company = (await self.api.submissions(located.filing.cik)).name
        return self._page(
            located.doc,
            located.key,
            page,
            filing=located.filing,
            company=company,
            url=located.url,
            item_label=located.label,
        )

    async def _exhibit(self, filing: Filing, doc_type: str) -> Located:
        docs = await self.api.filing_documents(filing)
        match = next((d for d in docs if d.doc_type.upper() == doc_type.upper()), None)
        if match is None:
            # EX-101.* are the XBRL attachments: data, not readable exhibits.
            types = sorted(
                {
                    d.doc_type
                    for d in docs
                    if d.doc_type.upper().startswith("EX-")
                    and not d.doc_type.upper().startswith("EX-101")
                }
            )
            msg = f"{doc_type} not in filing {filing.filing_id}"
            raise NotFoundError(msg, hints=[f"Exhibits in this filing: {', '.join(types)}"])
        doc = await self.document(filing, match.url)
        doc.sections = {"all": _whole(doc, match.description or doc_type)}
        return Located(filing=filing, doc=doc, key="all", url=match.url, label=doc_type)

    @staticmethod
    def _page(
        doc: ParsedDocument,
        key: str,
        page: int,
        *,
        filing: Filing,
        company: str | None,
        url: str,
        item_label: str | None = None,
    ) -> SectionPage:
        pages = paginate(doc, key)
        if not 1 <= page <= len(pages):
            msg = f"page {page} out of range 1..{len(pages)}"
            raise NotFoundError(msg)
        indexes = pages[page - 1]
        blocks = [doc.blocks[i] for i in indexes]
        return SectionPage(
            filing_id=filing.filing_id,
            form=filing.form,
            company=company,
            item=item_label or key,
            title=doc.sections[key].title,
            page=page,
            total_pages=len(pages),
            text="\n\n".join(doc.render_block(b) for b in blocks),
            table_ids=[b.table_id for b in blocks if b.table_id],
            source_url=url,
            available_items=list(doc.sections),
        )


def _whole(doc: ParsedDocument, title: str) -> Section:
    return Section(key="all", title=title, spans=[(0, len(doc.blocks))])
