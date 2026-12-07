"""Retrieval without models: tokenizer, chunking, fusion, the index with stand-in encoders, and
the evidence-recall metrics."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from tests.unit.filing_docs import ten_k
from tieout.errors import ConfigError
from tieout.evals.retrieval import Aligner, first_hit, shingles, summarize
from tieout.filings.parse import parse_document
from tieout.retrieval.bm25 import Bm25Index, tokenize
from tieout.retrieval.chunk import TARGET_CHARS, Chunk, chunk_document, number_chunks, split_prose
from tieout.retrieval.dense import EmbeddingStore, Vectors
from tieout.retrieval.hybrid import ChunkIndex, reciprocal_rank_fusion

URL = "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/doc.htm"


class BagOfWords:
    """A stand-in encoder: hashed word counts, unit length. Counts how often it encodes."""

    name = "bag-of-words"
    dim = 64

    def __init__(self) -> None:
        self.document_calls = 0

    def _encode(self, texts: Sequence[str]) -> Vectors:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"[a-z]+", text.lower()):
                out[row, sum(map(ord, word)) % self.dim] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        unit: Vectors = (out / np.where(norms == 0, 1, norms)).astype(np.float32)
        return unit

    def documents(self, texts: Sequence[str]) -> Vectors:
        self.document_calls += 1
        return self._encode(texts)

    def queries(self, texts: Sequence[str]) -> Vectors:
        return self._encode(texts)


class PrefersTables:
    """A stand-in reranker: tables first, then shorter texts."""

    name = "prefers-tables"

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        return [(10.0 if "|" in t else 0.0) - len(t) / 1e6 for t in texts]


def chunk(text: str, kind: str = "text") -> Chunk:
    return Chunk(chunk_id="", item="7", title="MD&A", kind=kind, text=text, source_url=URL)  # type: ignore[arg-type]


CHUNKS = number_chunks(
    [
        chunk("Net sales by reportable segment: Americas, Europe, Greater China, Japan."),
        chunk("We repurchased shares under the share repurchase program during the quarter."),
        chunk("| Segment | 2024 | 2023 |\n| Americas | 167,045 | 162,560 |", kind="table"),
        chunk("Research and development expense increased due to headcount."),
    ]
)


def test_tokenize_keeps_figures_whole_and_stems_words() -> None:
    tokens = tokenize("Revenues were $1,577.0 million in the quarter")
    assert "1577.0" in tokens  # thousands separators removed, the number kept as one token
    assert "revenu" in tokens  # stemmed: "revenue" in a query matches
    assert "the" not in tokens  # stopwords dropped
    assert tokenize("revenue") == ["revenu"]


def test_bm25_ranks_the_chunk_that_shares_the_rare_words() -> None:
    index = Bm25Index([c.index_text() for c in CHUNKS])
    [(best, score), *_] = index.search("share repurchases", 2)
    assert best == 1
    assert score > 0
    assert index.search("zebra", 3) == []  # no known word, no hits


def test_rrf_rewards_agreement_between_rankings() -> None:
    fused = reciprocal_rank_fusion([[3, 1, 2], [1, 2, 3]], k=60)
    assert [i for i, _ in fused] == [1, 3, 2]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_long_prose_splits_at_sentence_ends() -> None:
    sentence = "Net sales increased in every segment during the year. "
    pieces = split_prose(sentence * 80)
    assert len(pieces) > 1
    assert all(len(p) <= TARGET_CHARS + len(sentence) for p in pieces)
    assert all(p.rstrip().endswith(".") for p in pieces)


def test_chunks_follow_items_and_tables_stand_alone() -> None:
    chunks = number_chunks(list(chunk_document(parse_document(ten_k()), source_url=URL)))
    assert [c.chunk_id for c in chunks[:3]] == ["c0000", "c0001", "c0002"]
    items = {c.item for c in chunks}
    assert {"1", "1A", "7", "8"} <= items
    tables = [c for c in chunks if c.kind == "table"]
    assert tables
    assert all(c.table_id for c in tables)
    assert all(c.text.startswith(f"[Table {c.table_id}]") for c in tables)
    risk = next(c for c in chunks if c.item == "1A")
    assert risk.title is not None
    assert risk.title.startswith("Risk Factors")
    assert risk.index_text().startswith(risk.title)  # the title makes the chunk findable


def test_index_modes_rank_and_rerank(tmp_path: Path) -> None:
    encoder = BagOfWords()
    index = ChunkIndex(
        CHUNKS, encoder=encoder, reranker=PrefersTables(), store=EmbeddingStore(tmp_path)
    )
    query = "net sales by segment Americas"
    assert index.search(query, 1, "bm25")[0].chunk.chunk_id == "c0000"
    assert index.search(query, 1, "dense")[0].chunk.chunk_id == "c0000"
    hybrid = index.search(query, 4, "hybrid")
    assert hybrid[0].chunk.chunk_id == "c0000"
    assert [h.rank for h in hybrid] == [1, 2, 3, 4]
    assert index.search(query, 1, "rerank")[0].chunk.kind == "table"

    again = ChunkIndex(CHUNKS, encoder=encoder, store=EmbeddingStore(tmp_path))
    again.vectors()
    assert encoder.document_calls == 1  # the second index read the vectors from disk


def test_dense_modes_need_an_encoder() -> None:
    index = ChunkIndex(CHUNKS)
    assert index.search("segment", 1, "bm25")
    with pytest.raises(ConfigError, match="needs an encoder"):
        index.search("segment", 1, "hybrid")


def test_alignment_ignores_formatting_and_finds_split_passages() -> None:
    chunks = [
        "Cash and cash equivalents | $ 4,059 | $ 3,120",
        "Total assets were up, driven by inventory growth in every region we serve today",
        "and receivables across the wholesale business.",
        "Unrelated text about the board of directors and their committees.",
    ]
    aligner = Aligner(chunks)
    glued = aligner.align("Cashandcashequivalents $4,059 $3,120")  # PDF text, words glued
    assert glued.gold == (0,)
    split = aligner.align(
        "Total assets were up, driven by inventory growth in every region we serve today "
        "and receivables across the wholesale business."
    )
    assert split.gold == (1, 2)
    assert not aligner.align("A letter to shareholders that the filing does not print.").aligned
    assert shingles("") == frozenset()


def test_recall_and_mrr() -> None:
    assert first_hit([5, 2, 9], gold=[9, 2]) == 2
    assert first_hit([5, 2, 9], gold=[7]) is None
    assert first_hit([5, 2, 9], gold=[9], depth=2) is None
    summary = summarize([1, 3, None, 10], ks=(1, 3, 10))
    assert summary.n == 4
    assert summary.recall == {1: 0.25, 3: 0.5, 10: 0.75}
    assert summary.mrr == pytest.approx((1 + 1 / 3 + 1 / 10) / 4)
