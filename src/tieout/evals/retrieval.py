"""Evidence recall: does retrieval find the passage FinanceBench's answer comes from?

FinanceBench's evidence is text extracted from a company PDF; TieOut indexes the EDGAR HTML of the
same filing. The gold chunks of an evidence passage are found by text coverage, independently of
any retriever: the share of the passage's character 10-grams a chunk contains, after both are
lower-cased and stripped to letters and digits. Stripping makes the comparison blind to what PDF
extraction and HTML rendering do differently: words glued together ("Cashandcashequivalents"),
"$ 4,059" against "$4,059", table pipes, line breaks.

- A passage is aligned when one chunk covers at least `ALIGN_MIN` of it, or two or three
  consecutive chunks together do (a passage split across chunks); those chunks are its gold.
- With a single chunk, any other chunk covering at least `GOLD_SHARE` of the best coverage is
  gold too (the same table or paragraph printed in two places).
- Unaligned passages (evidence from pages the EDGAR filing does not have, such as a glossy annual
  report's letter) are reported and left out of recall.

The thresholds were set by reading alignments, before any retriever was run against them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

ALIGN_MIN = 0.6
GOLD_SHARE = 0.9
SHINGLE = 10
MAX_WINDOW = 3
KS = (1, 3, 5, 10)
DEPTH = 50  # ranks beyond this count as not found

_NOT_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def shingles(text: str, size: int = SHINGLE) -> frozenset[str]:
    """Character n-grams of the text lower-cased and stripped to letters and digits."""
    squashed = _NOT_ALNUM_RE.sub("", text.lower())
    if len(squashed) <= size:
        return frozenset({squashed}) if squashed else frozenset()
    return frozenset(squashed[i : i + size] for i in range(len(squashed) - size + 1))


@dataclass(frozen=True)
class Alignment:
    best: float  # coverage of the best single chunk, or of the best consecutive pair
    gold: tuple[int, ...]  # chunk positions; empty when not aligned

    @property
    def aligned(self) -> bool:
        return bool(self.gold)


def coverage(evidence: frozenset[str], chunk: frozenset[str]) -> float:
    return len(evidence & chunk) / len(evidence) if evidence else 0.0


class Aligner:
    """Text coverage of evidence passages against one filing's chunks."""

    def __init__(self, chunk_texts: Sequence[str]) -> None:
        self.sets = [shingles(t) for t in chunk_texts]

    def coverages(self, evidence_text: str) -> list[float]:
        evidence = shingles(evidence_text)
        return [coverage(evidence, c) for c in self.sets]

    def align(self, evidence_text: str) -> Alignment:
        evidence = shingles(evidence_text)
        if not evidence or not self.sets:
            return Alignment(0.0, ())
        single = [coverage(evidence, c) for c in self.sets]
        best = max(single)
        if best >= ALIGN_MIN:
            gold = tuple(i for i, s in enumerate(single) if s >= GOLD_SHARE * best)
            return Alignment(best, gold)
        for width in range(2, MAX_WINDOW + 1):  # a passage split across consecutive chunks
            windows = [
                (coverage(evidence, frozenset().union(*self.sets[i : i + width])), i)
                for i in range(len(single) - width + 1)
            ]
            window_cov, i = max(windows, default=(0.0, 0))
            best = max(best, window_cov)
            if window_cov >= ALIGN_MIN:
                return Alignment(window_cov, tuple(range(i, i + width)))
        return Alignment(best, ())


def first_hit(ranking: Sequence[int], gold: Sequence[int], depth: int = DEPTH) -> int | None:
    """1-based rank of the first gold chunk in the ranking, None if not within `depth`."""
    wanted = set(gold)
    for rank, item in enumerate(ranking[:depth], 1):
        if item in wanted:
            return rank
    return None


@dataclass(frozen=True)
class RecallSummary:
    n: int
    recall: dict[int, float]  # k -> share of passages with a gold chunk in the top k
    mrr: float  # mean reciprocal rank of the first gold chunk (0 beyond DEPTH)


def summarize(first_hits: Sequence[int | None], ks: Sequence[int] = KS) -> RecallSummary:
    n = len(first_hits)
    if n == 0:
        return RecallSummary(0, dict.fromkeys(ks, 0.0), 0.0)
    recall = {k: sum(1 for r in first_hits if r is not None and r <= k) / n for k in ks}
    mrr = sum(1 / r for r in first_hits if r is not None) / n
    return RecallSummary(n, recall, mrr)
