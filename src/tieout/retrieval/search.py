"""search_filing: the passages and tables of one filing that best match a question.

A filing's index covers its primary document and any Exhibit 13: some companies (Walmart until
fiscal 2020, for one) put MD&A and the financial statements in the annual report filed as
EX-13 and only refer to it from the 10-K's Items.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

import anyio
from pydantic import BaseModel

from tieout.errors import ConfigError
from tieout.filings.sections import SectionReader
from tieout.retrieval.chunk import Chunk, chunk_document, number_chunks
from tieout.retrieval.dense import EmbeddingStore, Encoder, encoder, require_retrieval_extra
from tieout.retrieval.hybrid import ChunkIndex, Hit, RetrievalMode
from tieout.retrieval.rerank import Qwen3Reranker, Reranker
from tieout.sec.edgar import parse_filing_id

MAX_HITS = 10
CACHED_INDEXES = 8


class SearchHit(BaseModel):
    chunk_id: str
    item: str | None
    title: str | None
    kind: str
    table_id: str | None
    score: float
    text: str
    source_url: str

    @classmethod
    def of(cls, hit: Hit) -> SearchHit:
        c = hit.chunk
        text = f"{c.context}\n{c.text}" if c.context else c.text
        return cls(
            chunk_id=c.chunk_id,
            item=c.item,
            title=c.title,
            kind=c.kind,
            table_id=c.table_id,
            score=hit.score,
            text=text,
            source_url=c.source_url,
        )


class FilingSearchHits(BaseModel):
    filing_id: str
    form: str
    query: str
    mode: RetrievalMode
    total_chunks: int
    hits: list[SearchHit]


def dense_available() -> bool:
    try:
        require_retrieval_extra()
    except ConfigError:
        return False
    return True


class FilingSearcher:
    """Builds (once per filing, a few kept in memory) and queries filing indexes."""

    def __init__(
        self,
        reader: SectionReader,
        *,
        mode: RetrievalMode = "rerank",
        embedder: str = "qwen3-0.6b",
        cache_dir: Path | None = None,
        encoder_override: Encoder | None = None,
        reranker_override: Reranker | None = None,
    ) -> None:
        self.reader = reader
        needs_models = mode != "bm25"
        if needs_models and encoder_override is None and not dense_available():
            mode = "bm25"  # the retrieval extra is not installed: lexical search only
        self.mode: RetrievalMode = mode
        self.encoder: Encoder | None = encoder_override or (
            encoder(embedder) if mode != "bm25" else None
        )
        self.reranker: Reranker | None = reranker_override or (
            Qwen3Reranker() if mode == "rerank" else None
        )
        self.store = EmbeddingStore(cache_dir / "embeddings") if cache_dir else None
        self._indexes: OrderedDict[str, ChunkIndex] = OrderedDict()
        # Concurrent searches (an eval run) share one GPU model: one model call at a time, and
        # one index build at a time, so a filing is never chunked and embedded twice at once.
        self._model_lock = anyio.Lock()
        self._build_lock = anyio.Lock()

    async def chunks(self, filing_id: str) -> list[Chunk]:
        located = await self.reader.locate(filing_id)
        chunks = list(chunk_document(located.doc, source_url=located.url))
        for doc in await self.reader.api.filing_documents(located.filing):
            if doc.doc_type.upper().startswith("EX-13"):
                parsed = await self.reader.document(located.filing, doc.url)
                chunks += chunk_document(
                    parsed,
                    source_url=doc.url,
                    label=doc.doc_type.upper(),
                    title=doc.description or "Annual report to shareholders",
                )
        return number_chunks(chunks)

    async def index(self, filing_id: str) -> ChunkIndex:
        key = "{}:{}".format(*parse_filing_id(filing_id))
        async with self._build_lock:
            if key in self._indexes:
                self._indexes.move_to_end(key)
                return self._indexes[key]
            index = ChunkIndex(
                await self.chunks(filing_id),
                encoder=self.encoder,
                reranker=self.reranker,
                store=self.store,
            )
            self._indexes[key] = index
            while len(self._indexes) > CACHED_INDEXES:
                self._indexes.popitem(last=False)
            return index

    async def search(self, filing_id: str, query: str, k: int = 5) -> FilingSearchHits:
        index = await self.index(filing_id)
        k = max(1, min(k, MAX_HITS))
        # Embedding and reranking are CPU/GPU work: keep the event loop free meanwhile.
        async with self._model_lock:
            hits = await anyio.to_thread.run_sync(lambda: index.search(query, k, self.mode))
        located = await self.reader.locate(filing_id)
        return FilingSearchHits(
            filing_id=located.filing.filing_id,
            form=located.filing.form,
            query=query,
            mode=self.mode,
            total_chunks=len(index.chunks),
            hits=[SearchHit.of(h) for h in hits],
        )
