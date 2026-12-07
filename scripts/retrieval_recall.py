"""Evidence recall@k of each retrieval mode on FinanceBench's 10-K and 10-Q questions.

Writes docs/evidence/retrieval-recall.md (aggregate numbers and question ids only: FinanceBench
is CC BY-NC) and the per-passage ranks to the cache. Runs locally at no API cost: SEC filings
(cached), the dataset (downloaded once) and the open models of the retrieval extra.

    uv run --extra retrieval python scripts/retrieval_recall.py
    uv run python scripts/retrieval_recall.py --align-only   # the weakest alignments, no models
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

import anyio

from tieout.config import get_settings
from tieout.evals.financebench import FinanceBenchItem, load, read_mappings
from tieout.evals.retrieval import (
    ALIGN_MIN,
    DEPTH,
    GOLD_SHARE,
    KS,
    MAX_WINDOW,
    Aligner,
    Alignment,
    first_hit,
    summarize,
)
from tieout.filings.sections import SectionReader
from tieout.retrieval.chunk import Chunk
from tieout.retrieval.dense import EmbeddingStore, encoder
from tieout.retrieval.hybrid import RERANK_DEPTH, ChunkIndex, RetrievalMode
from tieout.retrieval.rerank import Qwen3Reranker
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi

REPORT = Path("docs/evidence/retrieval-recall.md")
MODES: tuple[RetrievalMode, ...] = get_args(RetrievalMode)
UNALIGNED = Alignment(0.0, ())


@dataclass
class Target:
    item: FinanceBenchItem
    passage: int  # index of the evidence passage within the question
    text: str
    filing_id: str
    alignment: Alignment = UNALIGNED
    ranks: dict[str, int | None] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.item.financebench_id.removeprefix('financebench_id_')}#{self.passage}"


async def load_chunks(filing_ids: set[str]) -> dict[str, list[Chunk]]:
    out: dict[str, list[Chunk]] = {}
    async with SecClient(get_settings()) as client:
        searcher = FilingSearcher(SectionReader(EdgarApi(client)), mode="bm25")
        for n, fid in enumerate(sorted(filing_ids), 1):
            out[fid] = await searcher.chunks(fid)
            print(f"[{n}/{len(filing_ids)}] {fid}: {len(out[fid])} chunks", flush=True)
    return out


def targets_of(items: list[FinanceBenchItem]) -> list[Target]:
    maps = read_mappings()
    out = []
    for item in items:
        mapping = maps.get(item.doc_name)
        if mapping is None or mapping.filing_id is None:
            continue
        for i, ev in enumerate(item.evidence):
            if ev.doc_name == item.doc_name and ev.evidence_text.strip():
                out.append(Target(item, i, ev.evidence_text, mapping.filing_id))
    return out


def align(targets: list[Target], chunks: dict[str, list[Chunk]]) -> None:
    for fid, cs in chunks.items():  # one filing at a time: shingle sets are large
        aligner = Aligner([c.index_text() for c in cs])
        for t in targets:
            if t.filing_id == fid:
                t.alignment = aligner.align(t.text)


def print_weakest(targets: list[Target], chunks: dict[str, list[Chunk]], n: int = 12) -> None:
    for t in sorted(targets, key=lambda t: t.alignment.best)[:n]:
        print(f"--- {t.label} {t.item.doc_name} best={t.alignment.best:.2f} {t.alignment.gold}")
        print("  EVIDENCE:", " ".join(t.text.split())[:300])
        for g in t.alignment.gold:
            c = chunks[t.filing_id][g]
            print(f"  GOLD {g} [{c.item}/{c.kind}]:", " ".join(c.index_text().split())[:300])


def rank_all(
    targets: list[Target],
    chunks: dict[str, list[Chunk]],
    modes: tuple[RetrievalMode, ...],
    embedder: str,
) -> tuple[dict[str, float], float]:
    """Fill each aligned target's first-hit rank per mode; return seconds per mode and embedding."""
    enc = encoder(embedder) if any(m != "bm25" for m in modes) else None
    reranker = Qwen3Reranker() if "rerank" in modes else None
    store = EmbeddingStore(get_settings().cache_dir / "embeddings")
    seconds: dict[str, float] = dict.fromkeys(modes, 0.0)
    embedding = 0.0
    by_filing: dict[str, list[Target]] = {}
    for t in targets:
        if t.alignment.aligned:
            by_filing.setdefault(t.filing_id, []).append(t)
    for n, (fid, group) in enumerate(sorted(by_filing.items()), 1):
        index = ChunkIndex(chunks[fid], encoder=enc, reranker=reranker, store=store)
        if enc is not None:
            started = time.perf_counter()
            index.vectors()
            embedding += time.perf_counter() - started
        for mode in modes:
            started = time.perf_counter()
            for t in group:
                ranking = [i for i, _ in index.ranking(t.item.question, mode, DEPTH)]
                t.ranks[mode] = first_hit(ranking, t.alignment.gold)
            seconds[mode] += time.perf_counter() - started
        print(f"[{n}/{len(by_filing)}] {fid}: {len(group)} passages", flush=True)
    return seconds, embedding


def recall_table(targets: list[Target], modes: tuple[RetrievalMode, ...]) -> list[str]:
    aligned = [t for t in targets if t.alignment.aligned]
    lines = [
        "| Mode | n | " + " | ".join(f"Recall@{k}" for k in KS) + " | MRR |",
        "|" + " --- |" * (len(KS) + 3),
    ]
    for mode in modes:
        s = summarize([t.ranks.get(mode) for t in aligned])
        cells = " | ".join(f"{s.recall[k]:.1%}" for k in KS)
        lines.append(f"| `{mode}` | {s.n} | {cells} | {s.mrr:.3f} |")
    return lines


def write_report(
    *,
    targets: list[Target],
    chunks: dict[str, list[Chunk]],
    modes: tuple[RetrievalMode, ...],
    seconds: dict[str, float],
    embedding: float,
    embedder: str,
) -> list[str]:
    aligned = [t for t in targets if t.alignment.aligned]
    multi = sum(1 for t in aligned if len(t.alignment.gold) > 1)
    table = recall_table(targets, modes)
    lines = [
        "# Evidence recall on FinanceBench (10-K and 10-Q questions)",
        "",
        "Generated by `scripts/retrieval_recall.py`. For each FinanceBench evidence passage: "
        "searching the EDGAR filing with the question, does a chunk holding that passage rank "
        "in the top k? Search is within the one filing the question is about, as the agent "
        "searches after picking a filing. FinanceBench is CC BY-NC 4.0, so only aggregate "
        "numbers and question ids appear here.",
        "",
        "## Alignment",
        "",
        f"- Evidence passages of 10-K and 10-Q questions: {len(targets)} "
        f"({len({t.item.financebench_id for t in targets})} questions, {len(chunks)} filings, "
        f"{sum(len(c) for c in chunks.values()):,} chunks).",
        f"- Aligned to EDGAR chunks (character 10-gram coverage >= {ALIGN_MIN}): "
        f"{len(aligned)} ({len(aligned) / max(len(targets), 1):.0%}). {multi} have more than "
        f"one gold chunk: the passage spans up to {MAX_WINDOW} consecutive chunks, or a chunk "
        f"within {GOLD_SHARE:.0%} of the best coverage prints it again.",
        "- Not aligned, left out of recall: "
        + (", ".join(t.label for t in targets if not t.alignment.aligned) or "none")
        + ".",
        "",
        "## Recall",
        "",
        *table,
        "",
        f"Dense embeddings: `{embedder}`. `rerank` re-scores the top {RERANK_DEPTH} of `hybrid` "
        "with Qwen3-Reranker-0.6B. A passage counts as found at k when any of its gold chunks "
        f"ranks within k; MRR uses the first gold chunk's rank (0 beyond rank {DEPTH}).",
        "",
        "## Time on this machine (Apple M5 Pro, MPS)",
        "",
        f"- Embedding every chunk once (cached on disk afterwards): {embedding:.0f} s.",
        *(
            f"- `{mode}`: {secs / max(len(aligned), 1) * 1000:.0f} ms per query."
            for mode, secs in seconds.items()
        ),
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines))
    return table


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--align-only", action="store_true")
    parser.add_argument("--modes", default=",".join(MODES))
    parser.add_argument("--embedder", default="qwen3-0.6b")
    args = parser.parse_args()
    modes = tuple(m for m in MODES if m in args.modes.split(","))

    settings = get_settings()
    targets = targets_of([i for i in load(settings.cache_dir) if i.doc_type in ("10k", "10q")])
    chunks = anyio.run(load_chunks, {t.filing_id for t in targets})
    align(targets, chunks)
    print(f"\n{sum(t.alignment.aligned for t in targets)}/{len(targets)} passages aligned")
    if args.align_only:
        print_weakest(targets, chunks)
        return

    seconds, embedding = rank_all(targets, chunks, modes, args.embedder)
    table = write_report(
        targets=targets,
        chunks=chunks,
        modes=modes,
        seconds=seconds,
        embedding=embedding,
        embedder=args.embedder,
    )
    print("\n".join(table))
    dump = settings.cache_dir / "evals" / "retrieval-recall.json"
    dump.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "id": t.item.financebench_id,
            "passage": t.passage,
            "filing_id": t.filing_id,
            "coverage": round(t.alignment.best, 3),
            "gold": list(t.alignment.gold),
            "ranks": t.ranks,
        }
        for t in targets
    ]
    dump.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
