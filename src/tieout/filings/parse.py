"""Parse a 10-K, 10-Q or 8-K primary document into Item sections, tables and inline XBRL facts.

One pass over the HTML produces a flat list of blocks (paragraph text or a data table). Item
sections are spans of blocks between headings. Inline XBRL facts (`ix:nonFraction`) are
collected with their location, so a number printed in a table can be tied to the XBRL fact
behind it.

Pitfalls handled here (each has a test):
- `ix:header` holds hidden facts, contexts and units: it is parsed for facts, never shown as text.
- An `ix:nonFraction` displays an unsigned number; the sign comes from `sign="-"` and the
  magnitude from `scale`. Values are computed from the attributes, not from the printed text.
- The table of contents repeats every Item heading; TOC entries are skipped.
- 10-Q items restart numbering in Part II (MD&A is Part I Item 2; risk factors Part II Item 1A).
- Statement tables split "$", "(", ")" and "%" into their own cells; units live in captions.
- Running page headers/footers and page numbers are dropped.
- Some 10-Ks put the statements after Item 15 ("see F-1"); those pages are added to Item 8.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from lxml import etree
from lxml import html as lxml_html
from pydantic import BaseModel

from tieout.filings.numbers import DASHES, declared_scale, detect_scale, parse_number

IX_NS = "http://www.xbrl.org/2013/inlineXBRL"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

BLOCK_TAGS = frozenset(
    {
        "address", "article", "blockquote", "body", "center", "dd", "div", "dl", "dt",
        "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "ol", "p", "pre", "section", "tr", "ul",
    }
)  # fmt: skip
CELL_TAGS = frozenset({"td", "th"})
SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript"})

MAX_HEADING_CHARS = 220
SCALE_NAMES = {Decimal(1_000): "thousands", Decimal(10**6): "millions", Decimal(10**9): "billions"}
SCALE_LOOKBACK_BLOCKS = 4  # intro, heading, and page artifacts between them and the table
SCALE_TAIL_CHARS = 200  # the units close the introducing sentence
TOC_GAP_CHARS = 400


# --------------------------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------------------------


class TableData(BaseModel):
    table_id: str
    item: str | None = None
    caption: str | None = None
    scale: Decimal | None = None
    rows: list[list[str]]
    fact_ids: list[str] = []

    def to_markdown(self) -> str:
        width = max((len(r) for r in self.rows), default=0)
        if width == 0:
            return ""
        padded = [[c.replace("|", "\\|") for c in r] + [""] * (width - len(r)) for r in self.rows]
        head = f"[Table {self.table_id}]" + (f" {self.caption}" if self.caption else "")
        if self.scale is not None and detect_scale(self.caption or "") is None:
            head += f" (in {SCALE_NAMES.get(self.scale, format(self.scale, ','))})"
        lines = [head, "| " + " | ".join(padded[0]) + " |", "|" + " --- |" * width]
        lines += ["| " + " | ".join(r) + " |" for r in padded[1:]]
        return "\n".join(lines)


class InlineFact(BaseModel):
    fact_id: str
    concept: str
    value: Decimal | None
    display: str
    unit: str | None
    decimals: str | None
    scale: int
    period_start: date | None
    period_end: date | None
    dimensions: dict[str, str]
    hidden: bool
    item: str | None = None
    table_id: str | None = None


class Block(BaseModel):
    kind: Literal["text", "table"]
    text: str
    table_id: str | None = None


class Section(BaseModel):
    key: str  # "7", "1A" for 10-K; "I-2", "II-1A" for 10-Q; "2.02" for 8-K
    title: str
    spans: list[tuple[int, int]]  # [start, end) block ranges


class ParsedDocument(BaseModel):
    form: str | None
    dei: dict[str, str]
    blocks: list[Block]
    tables: dict[str, TableData]
    facts: list[InlineFact]
    sections: dict[str, Section]

    def section_blocks(self, key: str) -> list[Block]:
        section = self.sections[key]
        return [b for start, end in section.spans for b in self.blocks[start:end]]

    def render_block(self, block: Block) -> str:
        if block.kind == "table" and block.table_id:
            return self.tables[block.table_id].to_markdown()
        return block.text

    def section_text(self, key: str) -> str:
        return "\n\n".join(self.render_block(b) for b in self.section_blocks(key))


# --------------------------------------------------------------------------------------------
# Tree helpers (work for both the XML parser, with namespaces, and the HTML fallback parser,
# which lower-cases tags like "ix:nonfraction" and drops namespaces)
# --------------------------------------------------------------------------------------------


def _local(el: etree._Element) -> str:
    tag = el.tag
    if not isinstance(tag, str):
        return ""  # comments, processing instructions
    if tag.startswith("{"):
        return tag.split("}", 1)[1].lower()
    return tag.rsplit(":", 1)[-1].lower()


def _is_ix(el: etree._Element, local: str) -> bool:
    tag = el.tag
    if not isinstance(tag, str):
        return False
    if tag.startswith("{"):
        return tag.startswith(f"{{{IX_NS}}}") and _local(el) == local
    return tag.lower() == f"ix:{local}"


def _attr(el: etree._Element, name: str) -> str | None:
    value = el.get(name)
    if value is None:
        value = el.get(name.lower())
    return value


def _norm(text: str) -> str:
    return " ".join(
        text.replace("\N{NO-BREAK SPACE}", " ").replace("\N{ZERO WIDTH SPACE}", "").split()
    )


def _hidden(el: etree._Element) -> bool:
    style = (el.get("style") or "").replace(" ", "").lower()
    return "display:none" in style


def _parse_tree(data: bytes) -> etree._Element:
    """XHTML (inline XBRL) parses as XML, keeping namespaces; legacy HTML falls back."""
    parser = etree.XMLParser(
        recover=True, huge_tree=True, resolve_entities=False, no_network=True, remove_comments=True
    )
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError:
        root = None
    if root is not None and _local(root) == "html" and len(root):
        return root
    return lxml_html.fromstring(data)


# --------------------------------------------------------------------------------------------
# Inline XBRL contexts, units and values
# --------------------------------------------------------------------------------------------


class _Context(BaseModel):
    start: date | None
    end: date | None
    dimensions: dict[str, str]


def _contexts(root: etree._Element) -> dict[str, _Context]:
    out: dict[str, _Context] = {}
    for ctx in root.iter():
        if _local(ctx) != "context" or ctx.get("id") is None:
            continue
        start = end = None
        dims: dict[str, str] = {}
        for el in ctx.iter():
            local = _local(el)
            text = (el.text or "").strip()
            if local == "startdate" and text:
                start = date.fromisoformat(text[:10])
            elif local in ("enddate", "instant") and text:
                end = date.fromisoformat(text[:10])
            elif local == "explicitmember":
                dims[el.get("dimension") or "?"] = text
            elif local == "typedmember":
                dims[el.get("dimension") or "?"] = _norm(" ".join(el.itertext()))
        out[str(ctx.get("id"))] = _Context(start=start, end=end, dimensions=dims)
    return out


def _units(root: etree._Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for unit in root.iter():
        if _local(unit) != "unit" or unit.get("id") is None:
            continue
        num = [
            m.text or "" for m in unit.iter() if _local(m) == "measure" and _in(m, "unitnumerator")
        ]
        den = [
            m.text or ""
            for m in unit.iter()
            if _local(m) == "measure" and _in(m, "unitdenominator")
        ]
        plain = [m.text or "" for m in unit.iter() if _local(m) == "measure"]

        def clean(measures: list[str]) -> str:
            return "*".join(m.strip().rsplit(":", 1)[-1] for m in measures)

        out[str(unit.get("id"))] = f"{clean(num)}/{clean(den)}" if den else clean(plain)
    return out


_TOP_RE = re.compile(r"top:\s*(-?\d+(?:\.\d+)?)px", re.I)


def _line_top(el: etree._Element) -> int | None:
    """Height of an absolutely positioned element. Some filings are PDF pages converted to HTML:
    every word or cell is a `div` placed by `top`/`left`, with no `table` at all (General Mills'
    fiscal 2022 10-K). Siblings at the same `top` are one visual line and are read as one block,
    so a statement's row keeps its label and its figures together."""
    style = el.get("style") or ""
    if "absolute" not in style.lower():
        return None
    m = _TOP_RE.search(style)
    return round(float(m.group(1))) if m else None


def _in(el: etree._Element, ancestor_local: str) -> bool:
    parent = el.getparent()
    while parent is not None:
        if _local(parent) == ancestor_local:
            return True
        parent = parent.getparent()
    return False


_WORDS = {
    "no": 0, "none": 0, "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip


def _words_to_number(text: str) -> Decimal | None:
    total = 0
    for word in re.split(r"[\s\-]+", text.lower().strip()):
        if word not in _WORDS:
            return None
        total += _WORDS[word]
    return Decimal(total)


def fact_value(el: etree._Element) -> Decimal | None:
    """Exact value of an ix:nonFraction element, applying format, scale and sign."""
    if (el.get(XSI_NIL) or _attr(el, "xsi:nil") or "").lower() == "true":
        return None
    display = _norm("".join(el.itertext()))
    fmt = (_attr(el, "format") or "").rsplit(":", 1)[-1].lower()
    base: Decimal | None
    try:
        if fmt in {"fixed-zero", "fixedzero", "zerodash", "numdash"} or display in DASHES:
            base = Decimal(0)
        elif fmt in {"num-comma-decimal", "numcommadecimal", "numdotcomma"}:
            base = Decimal(re.sub(r"[^\d,]", "", display).replace(",", ".") or "x")
        elif fmt in {"numwordsen", "num-word-en"}:
            base = _words_to_number(display)
        else:
            digits = re.sub(r"[^\d.]", "", display)
            base = Decimal(digits) if digits else None
    except InvalidOperation:
        return None
    if base is None:
        return None
    value = base.scaleb(int(_attr(el, "scale") or 0))
    return -value if _attr(el, "sign") == "-" else value


# --------------------------------------------------------------------------------------------
# Block builder
# --------------------------------------------------------------------------------------------


def _header_scale(caption: str | None, rows: list[list[str]]) -> Decimal | None:
    """Units the table states itself: in its caption, a header cell ("(millions, except
    footnotes)", "Millions of dollars") or anywhere in its first rows ("dollars in millions")."""
    head = rows[:3]
    texts = [caption or "", *(cell for row in head for cell in row), " ".join(map(" ".join, head))]
    return next((s for text in texts if (s := detect_scale(text)) is not None), None)


def _merge_cells(texts: list[str]) -> list[str]:
    """['$', '1,234', ''] → ['$1,234']; ['(12', ')'] → ['(12)']; ['5.1', '%'] → ['5.1%']."""
    out: list[str] = []
    prefix = ""
    for t in texts:
        if not t:
            continue
        if t in {"$", "(", "$(", "($", "\N{EURO SIGN}", "\N{POUND SIGN}"}:
            prefix += t
            continue
        if t in {")", "%", ")%", "%)"} and out:
            out[-1] += t
            continue
        out.append(prefix + t)
        prefix = ""
    if prefix:
        out.append(prefix)
    return out


class _Builder:
    def __init__(self, contexts: dict[str, _Context], units: dict[str, str]) -> None:
        self.contexts = contexts
        self.units = units
        self.blocks: list[Block] = []
        self.tables: dict[str, TableData] = {}
        self.facts: list[InlineFact] = []
        self.fact_block: dict[str, int] = {}
        self.dei: dict[str, str] = {}
        self._buf: list[str] = []
        self._header: list[etree._Element] = []
        self.declared: Decimal | None = None  # units the document last stated for what follows

    # -- facts --------------------------------------------------------------------------------
    def add_fact(
        self, el: etree._Element, *, hidden: bool, block: int | None, table_id: str | None
    ) -> str | None:
        concept = _attr(el, "name")
        ctx_id = _attr(el, "contextRef")
        if not concept or not ctx_id:
            return None
        ctx = self.contexts.get(ctx_id)
        fact_id = el.get("id") or f"F{len(self.facts) + 1}"
        unit_ref = _attr(el, "unitRef")
        self.facts.append(
            InlineFact(
                fact_id=fact_id,
                concept=concept,
                value=fact_value(el),
                display=_norm("".join(el.itertext())),
                unit=self.units.get(unit_ref, unit_ref) if unit_ref else None,
                decimals=_attr(el, "decimals"),
                scale=int(_attr(el, "scale") or 0),
                period_start=ctx.start if ctx else None,
                period_end=ctx.end if ctx else None,
                dimensions=ctx.dimensions if ctx else {},
                hidden=hidden,
                table_id=table_id,
            )
        )
        if block is not None:
            self.fact_block[fact_id] = block
        return fact_id

    def add_dei(self, el: etree._Element) -> None:
        name = _attr(el, "name") or ""
        if name.lower().startswith("dei:"):
            self.dei.setdefault(name.split(":", 1)[1], _norm(" ".join(el.itertext())))

    # -- text ---------------------------------------------------------------------------------
    def flush(self) -> None:
        text = _norm("".join(self._buf))
        self._buf.clear()
        if text:
            self.blocks.append(Block(kind="text", text=text))
            self.declared = declared_scale(text) or self.declared

    def walk(self, el: etree._Element, *, same_line: bool = False) -> None:
        """Walk `el` into blocks. `same_line`: an absolutely positioned element at the same
        height as its previous sibling, so the same visual line (see `_line_top`)."""
        tag = _local(el)
        if not tag or tag in SKIP_TAGS:
            return
        if _is_ix(el, "header"):
            self._header.append(el)
            return
        if _hidden(el):
            # Inline XBRL filings wrap ix:header in a display:none div: keep it for its facts.
            self._header.extend(h for h in el.iter() if _is_ix(h, "header"))
            return
        if tag == "table" and self._data_table(el):
            return
        if _is_ix(el, "nonfraction"):
            self.add_fact(el, hidden=False, block=len(self.blocks), table_id=None)
        elif _is_ix(el, "nonnumeric"):
            self.add_dei(el)
        is_block = tag in BLOCK_TAGS
        positioned = _line_top(el) is not None
        if is_block and not same_line:
            self.flush()
        if tag in CELL_TAGS or tag == "br" or same_line:
            self._buf.append(" ")
        if el.text:
            self._buf.append(el.text)
        previous_top: int | None = None
        for child in el:
            top = _line_top(child)
            self.walk(child, same_line=top is not None and top == previous_top)
            previous_top = top
            if child.tail:
                self._buf.append(child.tail)
        if is_block and not positioned:
            self.flush()

    def _data_table(self, el: etree._Element) -> bool:
        """Emit `el` as a table block if it holds data; layout tables are walked as text."""
        rows: list[list[str]] = []
        for tr in el.iter():
            if _local(tr) != "tr":
                continue
            cells = [c for c in tr if _local(c) in CELL_TAGS]
            merged = _merge_cells([_norm(" ".join(c.itertext())) for c in cells])
            if merged:
                rows.append(merged)
        numeric = sum(parse_number(c) is not None for r in rows for c in r[1:])
        if len(rows) < 2 or numeric < 2:
            return False

        self.flush()
        table_id = f"T{len(self.tables) + 1}"
        index = len(self.blocks)
        fact_ids = [
            fid
            for f in el.iter()
            if _is_ix(f, "nonfraction")
            and (fid := self.add_fact(f, hidden=False, block=index, table_id=table_id))
        ]
        caption = self._caption()
        self.tables[table_id] = TableData(
            table_id=table_id,
            caption=caption,
            scale=_header_scale(caption, rows) or self._context_scale() or self.declared,
            rows=rows,
            fact_ids=fact_ids,
        )
        self.blocks.append(Block(kind="table", text=f"[Table {table_id}]", table_id=table_id))
        return True

    def _context_scale(self) -> Decimal | None:
        """Units stated before the caption: '... as follows (in millions):' ends the paragraph
        that introduces one or more tables, often with a short heading in between."""
        for block in reversed(self.blocks[-SCALE_LOOKBACK_BLOCKS:]):
            if block.kind == "table" and block.table_id:
                return self.tables[block.table_id].scale  # a run of tables shares its intro
            found = detect_scale(block.text[-SCALE_TAIL_CHARS:])
            if found or len(block.text) > MAX_HEADING_CHARS:
                return found  # a paragraph that names no units ends the run
        return None

    def _caption(self) -> str | None:
        """The short text right before a table, if it reads like a caption."""
        if self.blocks and self.blocks[-1].kind == "text" and len(self.blocks[-1].text) <= 250:
            return self.blocks[-1].text
        return None

    def finish(self) -> None:
        self.flush()
        for header in self._header:
            for el in header.iter():
                if _is_ix(el, "nonfraction"):
                    self.add_fact(el, hidden=True, block=None, table_id=None)
                elif _is_ix(el, "nonnumeric"):
                    self.add_dei(el)


# --------------------------------------------------------------------------------------------
# Artifacts (page numbers, running headers) and Item segmentation
# --------------------------------------------------------------------------------------------

_PAGE_NUMBER_RE = re.compile(r"^(?:page\s+)?(?:[a-z]-)?\d{1,3}$|^[ivxl]{1,6}$", re.I)


def _artifact_key(text: str) -> str:
    # Item labels count by exact text: Amazon's "Item 10." ... "Item 16." on their own lines are
    # headings, while Microsoft's "Item 2" repeated atop every page is a running header.
    if _ITEM_RE.match(text):
        return text.lower()
    return re.sub(r"\d+", "#", text.lower())


def _artifact_keys(blocks: list[Block]) -> set[str]:
    counts = Counter(
        _artifact_key(b.text) for b in blocks if b.kind == "text" and len(b.text) <= 120
    )
    return {
        k
        for k, n in counts.items()
        if n >= 5 and ("#" in k or "table of contents" in k or "form 10-" in k or _ITEM_RE.match(k))
    }


def _drop_artifacts(blocks: list[Block]) -> tuple[list[Block], dict[int, int]]:
    noise = _artifact_keys(blocks)
    kept: list[Block] = []
    remap: dict[int, int] = {}
    for i, b in enumerate(blocks):
        if b.kind == "text" and (_PAGE_NUMBER_RE.match(b.text) or _artifact_key(b.text) in noise):
            continue
        remap[i] = len(kept)
        kept.append(b)
    return kept, remap


_SEP = r"[\s.,:\-\N{EN DASH}\N{EM DASH}]*"
_ITEM_RE = re.compile(
    rf"^(?:part\s+(?P<part>iv|i{{1,3}})\b{_SEP})?item\s*(?P<num>\d{{1,2}})(?P<letter>[a-d])?"
    rf"(?![\d.]\d)\b{_SEP}(?P<title>.*)$",
    re.I,
)
_ITEM_8K_RE = re.compile(rf"^item\s*(?P<num>\d\.\d{{2}}){_SEP}(?P<title>.*)$", re.I)
_PART_RE = re.compile(rf"^part\s+(?P<part>iv|i{{1,3}})\b{_SEP}(?P<rest>.*)$", re.I)
_TRAILING_PAGE_RE = re.compile(r"\s\d{1,3}$")
_AUDITOR_RE = re.compile(r"report of independent registered public accounting firm", re.I)


class _Candidate(BaseModel):
    index: int
    key: str
    title: str
    toc_like: bool


def _candidates(blocks: list[Block], form: str) -> list[_Candidate]:
    is_10q = form.startswith("10-Q")
    is_8k = form.startswith("8-K")
    part = "I"
    found: list[_Candidate] = []
    for i, b in enumerate(blocks):
        if b.kind != "text" or len(b.text) > MAX_HEADING_CHARS:
            continue
        text = b.text
        p = _PART_RE.match(text)
        if p and not _ITEM_RE.match(text):
            part = p.group("part").upper()
            continue
        if is_8k:
            m8 = _ITEM_8K_RE.match(text)
            if m8:
                found.append(
                    _Candidate(
                        index=i,
                        key=m8.group("num"),
                        title=m8.group("title").strip(),
                        toc_like=bool(_TRAILING_PAGE_RE.search(text)),
                    )
                )
            continue
        m = _ITEM_RE.match(text)
        if not m:
            continue
        if m.group("part"):
            part = m.group("part").upper()
        number = f"{int(m.group('num'))}{(m.group('letter') or '').upper()}"
        key = f"{part}-{number}" if is_10q else number
        found.append(
            _Candidate(
                index=i,
                key=key,
                title=m.group("title").strip() or _title_after(blocks, i),
                toc_like=bool(_TRAILING_PAGE_RE.search(text)),
            )
        )
    return found


def _title_after(blocks: list[Block], i: int) -> str:
    """'ITEM 1C.' alone in its cell: the title is the next short line (Walmart's layout)."""
    nxt = blocks[i + 1] if i + 1 < len(blocks) else None
    if nxt is None or nxt.kind != "text" or len(nxt.text) > 150 or _ITEM_RE.match(nxt.text):
        return ""
    return nxt.text


_SIGNATURES_RE = re.compile(r"^signatures?:?$", re.I)
_PARTS_10K = (("I", 4), ("II", 9), ("III", 14), ("IV", 99))  # Part, last Item number in it


def _part_of(key: str, form: str) -> str | None:
    """'I-2' → 'I' in a 10-Q; '9C' → 'II' in a 10-K; None for an 8-K."""
    if form.startswith("10-Q"):
        return key.partition("-")[0]
    m = re.match(r"\d+", key)
    if not form.startswith("10-K") or not m:
        return None
    return next(part for part, last in _PARTS_10K if int(m.group()) <= last)


def _section_end(blocks: list[Block], start: int, limit: int, part: str | None) -> int:
    """An Item ends at the next Item, or earlier at the heading of another Part (with that
    Part's preamble) or at the signatures, none of which belong to it. Running page headers
    repeat the Item's own Part ("PART I" atop every page) and do not end it."""
    for j in range(start + 1, limit):
        b = blocks[j]
        if b.kind != "text":
            continue
        if _SIGNATURES_RE.match(b.text):
            return j
        p = _PART_RE.match(b.text) if part and len(b.text) <= 80 else None
        if p and p.group("part").upper() != part:
            return j
    return limit


def _text_between(blocks: list[Block], start: int, end: int) -> int:
    return sum(len(b.text) for b in blocks[start + 1 : end])


def segment(blocks: list[Block], form: str) -> dict[str, Section]:
    """Find Item headings and turn them into sections of blocks."""
    cands = _candidates(blocks, form)
    # A candidate is a TOC entry if almost no text follows it before the next heading, or it
    # ends with a page number, and the same Item appears again later.
    keep: list[_Candidate] = []
    for n, c in enumerate(cands):
        nxt = cands[n + 1].index if n + 1 < len(cands) else len(blocks)
        later = any(o.key == c.key for o in cands[n + 1 :])
        tocish = c.toc_like or _text_between(blocks, c.index, nxt) < TOC_GAP_CHARS
        if later and tocish:
            continue
        if any(k.key == c.key for k in keep):
            continue
        keep.append(c)
    keep.sort(key=lambda c: c.index)

    sections: dict[str, Section] = {}
    for n, c in enumerate(keep):
        limit = keep[n + 1].index if n + 1 < len(keep) else len(blocks)
        end = _section_end(blocks, c.index, limit, _part_of(c.key, form))
        sections[c.key] = Section(key=c.key, title=c.title, spans=[(c.index, end)])

    _attach_f_pages(sections, blocks, form)
    return sections


def _attach_f_pages(sections: dict[str, Section], blocks: list[Block], form: str) -> None:
    """'Item 8. See F-1': move the financial-statement pages at the end into Item 8."""
    if not form.startswith("10-K") or "8" not in sections:
        return
    item8 = sections["8"]
    start8, end8 = item8.spans[0]
    if _text_between(blocks, start8 - 1, end8) >= 3000:
        return
    last_start = max(s.spans[0][0] for s in sections.values())
    tail = range(max(end8, last_start), len(blocks))
    j = next((j for j in tail if _auditor_report(blocks[j], heading=False)), None)
    end = len(blocks)
    if j is None:
        # Statements placed between later Items (Chevron's financial section follows Item 14):
        # the first heading of an auditor's report after Item 8, up to the next Item.
        after8 = range(end8, len(blocks))
        j = next((j for j in after8 if _auditor_report(blocks[j], heading=True)), None)
        if j is None:
            return
        end = next((s.spans[-1][1] for s in sections.values() if _contains(s, j)), end)
    for s in sections.values():  # the section that contained these pages now stops
        s_start, s_end = s.spans[-1]
        if s_start < j < s_end:
            s.spans[-1] = (s_start, j)
    item8.spans.append((j, end))


def _auditor_report(block: Block, *, heading: bool) -> bool:
    if block.kind != "text":
        return False
    if heading:
        return len(block.text) <= MAX_HEADING_CHARS and _AUDITOR_RE.match(block.text) is not None
    return _AUDITOR_RE.search(block.text) is not None


def _contains(section: Section, index: int) -> bool:
    start, end = section.spans[-1]
    return start < index < end


# --------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------


def parse_document(data: bytes, *, form: str | None = None) -> ParsedDocument:
    root = _parse_tree(data)
    builder = _Builder(_contexts(root), _units(root))
    body = next((el for el in root.iter() if _local(el) == "body"), root)
    builder.walk(body)
    builder.finish()

    blocks, remap = _drop_artifacts(builder.blocks)
    doc_form = (form or builder.dei.get("DocumentType") or "").upper() or None
    sections = segment(blocks, doc_form or "")

    def item_of(block_index: int) -> str | None:
        for s in sections.values():
            if any(a <= block_index < b for a, b in s.spans):
                return s.key
        return None

    for table in builder.tables.values():
        index = next(
            (remap[i] for i, b in enumerate(builder.blocks) if b.table_id == table.table_id),
            None,
        )
        table.item = item_of(index) if index is not None else None
    for fact in builder.facts:
        old = builder.fact_block.get(fact.fact_id)
        if old is not None and old in remap:
            fact.item = item_of(remap[old])

    return ParsedDocument(
        form=doc_form,
        dei=builder.dei,
        blocks=blocks,
        tables=builder.tables,
        facts=builder.facts,
        sections=sections,
    )
