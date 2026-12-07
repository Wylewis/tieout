"""Section-aware chunks of a filing document: the unit that retrieval ranks.

- A chunk never crosses a section boundary, so every hit names its Item.
- Prose is grouped into chunks of about `TARGET_CHARS` (~400 tokens); a longer paragraph is cut at
  sentence ends.
- Every table is a chunk of its own, rendered as Markdown with its id, caption and units. The
  short blocks just before it (a statement's heading, "in millions") go with it as context,
  because filings rarely caption tables. A table longer than `MAX_TABLE_CHARS` is split by rows,
  its header row repeated in each part.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel

from tieout.filings.parse import Block, ParsedDocument, TableData

TARGET_CHARS = 1_600
MAX_TABLE_CHARS = 4_000
CONTEXT_CHARS = 300
CONTEXT_BLOCKS = 3

_SENTENCE_END_RE = re.compile(r"(?<=[.;:!?])\s+(?=[A-Z(\"\N{LEFT DOUBLE QUOTATION MARK}])")


class Chunk(BaseModel):
    chunk_id: str  # "c0042": unique within one filing's index, in document order
    item: str | None  # Item key ("7", "I-2"), exhibit ("EX-13"), None: cover page, contents
    title: str | None  # the Item's title or the exhibit's description
    kind: Literal["text", "table"]
    table_id: str | None = None
    context: str | None = None  # what introduces a table: its heading, its units
    text: str
    source_url: str

    def index_text(self) -> str:
        """What retrieval sees: the section title and table context make the chunk findable."""
        return "\n".join(p for p in (self.title, self.context, self.text) if p)


def _owners(doc: ParsedDocument) -> list[str | None]:
    owner: list[str | None] = [None] * len(doc.blocks)
    for key, section in doc.sections.items():
        for start, end in section.spans:
            for i in range(start, min(end, len(owner))):
                owner[i] = key
    return owner


def split_prose(text: str, limit: int = TARGET_CHARS) -> list[str]:
    """Cut a long paragraph at sentence ends into pieces of at most about `limit` characters."""
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END_RE.split(text):
        if current and len(current) + len(sentence) + 1 > limit:
            pieces.append(current)
            current = ""
        current = f"{current} {sentence}" if current else sentence
        while len(current) > limit:  # one sentence longer than the limit: cut at a space
            cut = current.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            pieces.append(current[:cut])
            current = current[cut:].lstrip()
    if current:
        pieces.append(current)
    return pieces


def table_parts(table: TableData, limit: int = MAX_TABLE_CHARS) -> list[str]:
    """The table as Markdown, split by rows when long; each part repeats the header row."""
    whole = table.to_markdown()
    if len(whole) <= limit or len(table.rows) < 3:
        return [whole] if whole else []
    header, body = table.rows[0], table.rows[1:]
    parts: list[list[list[str]]] = [[]]
    size = len(header) * 8
    for row in body:
        length = sum(len(c) + 3 for c in row) + 2
        if parts[-1] and size + length > limit:
            parts.append([])
            size = len(header) * 8
        parts[-1].append(row)
        size += length
    return [table.model_copy(update={"rows": [header, *rows]}).to_markdown() for rows in parts]


def _table_context(blocks: list[Block], i: int, owner: list[str | None]) -> str | None:
    """Short text blocks right before a table, in the same section."""
    picked: list[str] = []
    size = 0
    j = i - 1
    while j >= 0 and len(picked) < CONTEXT_BLOCKS and owner[j] == owner[i]:
        block = blocks[j]
        if block.kind != "text":
            break
        text = block.text.strip()
        if size + len(text) > CONTEXT_CHARS:
            break
        if text:
            picked.append(text)
            size += len(text)
        j -= 1
    return " / ".join(reversed(picked)) or None


def chunk_document(
    doc: ParsedDocument,
    *,
    source_url: str,
    label: str | None = None,
    title: str | None = None,
) -> Iterator[Chunk]:
    """Chunks of one document in order, without ids (the index numbers them).

    `label` and `title` name an exhibit ("EX-13", "Annual Report"): every chunk then belongs
    to it instead of to an Item of the primary document.
    """
    owner = _owners(doc)
    buffer: list[str] = []
    size = 0
    current: tuple[str | None, str | None] = (None, None)  # (item, title) of the buffer

    def section(i: int) -> tuple[str | None, str | None]:
        if label is not None:
            return label, title
        key = owner[i]
        return key, doc.sections[key].title if key else None

    def flush() -> Iterator[Chunk]:
        nonlocal buffer, size
        if buffer:
            yield Chunk(
                chunk_id="",
                item=current[0],
                title=current[1],
                kind="text",
                text="\n\n".join(buffer),
                source_url=source_url,
            )
        buffer, size = [], 0

    for i, block in enumerate(doc.blocks):
        key, name = section(i)
        if key != current[0]:
            yield from flush()
            current = (key, name)
        if block.kind == "table" and block.table_id and block.table_id in doc.tables:
            yield from flush()
            context = _table_context(doc.blocks, i, owner)
            parts = table_parts(doc.tables[block.table_id])
            for n, part in enumerate(parts, 1):
                note = f"part {n} of {len(parts)}" if len(parts) > 1 else None
                yield Chunk(
                    chunk_id="",
                    item=key,
                    title=name,
                    kind="table",
                    table_id=block.table_id,
                    context=" / ".join(p for p in (context, note) if p) or None,
                    text=part,
                    source_url=source_url,
                )
            continue
        text = block.text.strip()
        if not text:
            continue
        for piece in split_prose(text):
            if buffer and size + len(piece) > TARGET_CHARS:
                yield from flush()
            buffer.append(piece)
            size += len(piece) + 2
    yield from flush()


def number_chunks(chunks: list[Chunk]) -> list[Chunk]:
    return [c.model_copy(update={"chunk_id": f"c{i:04d}"}) for i, c in enumerate(chunks)]
