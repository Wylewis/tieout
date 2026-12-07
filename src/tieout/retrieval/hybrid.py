"""Search one filing's chunks: BM25, dense, both fused by reciprocal rank, then reranked.

Modes, from cheapest to most thorough:
- `bm25`: lexical; finds the exact line items and figures a question names.
- `dense`: embeddings; finds paraphrases ("capex" for "purchases of property and equipment").
- `hybrid`: reciprocal rank fusion of both rankings (k=60, Cormack et al. 2009). Ranks, not
  scores, are fused, so BM25 and cosine scores never need calibrating against each other.
- `rerank`: the `hybrid` head re-scored by a cross-encoder reading query and chunk together.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from tieout.errors import ConfigError
from tieout.retrieval.bm25 import Bm25Index
from tieout.retrieval.chunk import Chunk
from tieout.retrieval.dense import EmbeddingStore, Encoder, Vectors, top_k
from tieout.retrieval.rerank import Reranker

RetrievalMode = Literal["bm25", "dense", "hybrid", "rerank"]
RRF_K = 60
CANDIDATES = 50  # each ranking's depth before fusion
RERANK_DEPTH = 30  # fused candidates the cross-encoder reads


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[int]], k: int = RRF_K
) -> list[tuple[int, float]]:
    """Sum of 1 / (k + rank) over the rankings each item appears in; ties keep item order."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


class Hit(BaseModel):
    chunk: Chunk
    score: float
    rank: int


class ChunkIndex:
    """Everything retrieval needs for one filing. Dense vectors are computed on first use."""

    def __init__(
        self,
        chunks: list[Chunk],
        *,
        encoder: Encoder | None = None,
        reranker: Reranker | None = None,
        store: EmbeddingStore | None = None,
    ) -> None:
        self.chunks = chunks
        self.texts = [c.index_text() for c in chunks]
        self.encoder = encoder
        self.reranker = reranker
        self.store = store
        self._bm25 = Bm25Index(self.texts)
        self._vectors: Vectors | None = None

    def vectors(self) -> Vectors:
        if self.encoder is None:
            msg = "dense retrieval needs an encoder"
            raise ConfigError(msg)
        if self._vectors is None:
            self._vectors = (
                self.store.documents(self.encoder, self.texts)
                if self.store
                else self.encoder.documents(self.texts)
            )
        return self._vectors

    def ranking(
        self, query: str, mode: RetrievalMode, depth: int = CANDIDATES
    ) -> list[tuple[int, float]]:
        lexical = self._bm25.search(query, depth)
        if mode == "bm25":
            return lexical
        if self.encoder is None:
            msg = f"retrieval mode {mode!r} needs an encoder"
            raise ConfigError(msg)
        dense = top_k(self.encoder.queries([query])[0], self.vectors(), depth)
        if mode == "dense":
            return dense
        fused = reciprocal_rank_fusion([[i for i, _ in lexical], [i for i, _ in dense]])[:depth]
        if mode == "hybrid":
            return fused
        if self.reranker is None:
            msg = "retrieval mode 'rerank' needs a reranker"
            raise ConfigError(msg)
        head = [i for i, _ in fused[:RERANK_DEPTH]]
        scores = self.reranker.scores(query, [self.texts[i] for i in head])
        reranked = sorted(zip(head, scores, strict=True), key=lambda kv: -kv[1])
        return reranked + [(i, 0.0) for i, _ in fused[RERANK_DEPTH:]]

    def search(self, query: str, k: int = 8, mode: RetrievalMode = "hybrid") -> list[Hit]:
        ranked = self.ranking(query, mode, max(k, CANDIDATES))[:k]
        return [
            Hit(chunk=self.chunks[i], score=round(score, 4), rank=n)
            for n, (i, score) in enumerate(ranked, 1)
        ]
