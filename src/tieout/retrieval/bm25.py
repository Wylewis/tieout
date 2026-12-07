"""BM25 over one filing's chunks: `bm25s` (Lucene scoring) with a tokenizer for financial text.

The default tokenizers of search libraries cut "1,577" into "1" and "577" and drop one-character
tokens, so a figure a question quotes never matches the table that prints it. Here thousands
separators are removed first ("1,577" -> "1577"), numbers stay whole, words are lower-cased,
stemmed (Snowball English: "revenues" -> "revenu") and stopwords dropped.
"""

from __future__ import annotations

import re
from functools import lru_cache

import bm25s
import Stemmer
from bm25s.stopwords import STOPWORDS_EN

_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[^\W\d_]+")
_STOPWORDS = frozenset(STOPWORDS_EN)


@lru_cache(maxsize=1)
def _stemmer() -> Stemmer.Stemmer:
    return Stemmer.Stemmer("english")


def tokenize(text: str) -> list[str]:
    """'Revenues were $1,577.0 million' -> ['revenu', '1577.0', 'million']."""
    text = _THOUSANDS_RE.sub("", text.lower())
    tokens = [t for t in _TOKEN_RE.findall(text) if t not in _STOPWORDS]
    words = [t for t in tokens if not t[0].isdigit()]
    stems = iter(_stemmer().stemWords(words))
    return [t if t[0].isdigit() else next(stems) for t in tokens]


class Bm25Index:
    """BM25 over a fixed list of texts; `search` returns (position, score), best first."""

    def __init__(self, texts: list[str]) -> None:
        self.size = len(texts)
        self._retriever = bm25s.BM25()
        self._retriever.index([tokenize(t) for t in texts], show_progress=False)
        self._vocab = frozenset(self._retriever.vocab_dict)

    def search(self, query: str, k: int) -> list[tuple[int, float]]:
        tokens = [t for t in tokenize(query) if t in self._vocab]
        if not tokens or self.size == 0:
            return []
        docs, scores = self._retriever.retrieve([tokens], k=min(k, self.size), show_progress=False)
        return [(int(d), float(s)) for d, s in zip(docs[0], scores[0], strict=True) if s > 0]
