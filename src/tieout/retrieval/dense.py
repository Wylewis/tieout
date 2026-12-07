"""Dense retrieval: chunk embeddings from a local open model, cached on disk.

Models run locally (Apple MPS, CUDA or CPU) through `sentence-transformers`, an optional
dependency: `uv sync --extra retrieval`. Embeddings are cached by content (model id and chunk
texts), so a filing is embedded once.

Qwen3-Embedding expects an instruction before each query and none before documents; the
instruction here describes this task instead of the model card's generic web search one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from tieout.errors import ConfigError

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

Vectors = NDArray[np.float32]

QWEN3_QUERY_PROMPT = (
    "Instruct: Given a question about a company's SEC filing, retrieve the passages and "
    "tables of the filing that answer it\nQuery:"
)


@dataclass(frozen=True)
class EmbedderSpec:
    name: str
    model_id: str
    query_prompt: str | None
    max_seq_length: int = 1024


EMBEDDERS = {
    s.name: s
    for s in (
        EmbedderSpec("qwen3-0.6b", "Qwen/Qwen3-Embedding-0.6B", QWEN3_QUERY_PROMPT),
        EmbedderSpec("bge-m3", "BAAI/bge-m3", None),
    )
}


class Encoder(Protocol):
    """Turns texts into unit-length vectors; queries and documents may be encoded differently."""

    @property
    def name(self) -> str: ...

    def documents(self, texts: Sequence[str]) -> Vectors: ...

    def queries(self, texts: Sequence[str]) -> Vectors: ...


def require_retrieval_extra() -> None:
    try:
        import sentence_transformers  # noqa: F401, PLC0415 - optional dependency
    except ImportError as err:
        msg = "dense retrieval needs the retrieval extra: uv sync --extra retrieval"
        raise ConfigError(msg) from err


@cache
def _load(model_id: str, max_seq_length: int) -> SentenceTransformer:
    require_retrieval_extra()
    from sentence_transformers import SentenceTransformer  # noqa: PLC0415

    model = SentenceTransformer(model_id)
    model.max_seq_length = max_seq_length
    return model


class SentenceEncoder:
    def __init__(self, spec: EmbedderSpec, *, batch_size: int = 16) -> None:
        self.spec = spec
        self.batch_size = batch_size

    @property
    def name(self) -> str:
        return self.spec.name

    def _encode(self, texts: Sequence[str], prompt: str | None) -> Vectors:
        model = _load(self.spec.model_id, self.spec.max_seq_length)
        vectors = model.encode(
            list(texts),
            prompt=prompt,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)

    def documents(self, texts: Sequence[str]) -> Vectors:
        return self._encode(texts, None)

    def queries(self, texts: Sequence[str]) -> Vectors:
        return self._encode(texts, self.spec.query_prompt)


def encoder(name: str = "qwen3-0.6b") -> SentenceEncoder:
    if name not in EMBEDDERS:
        msg = f"unknown embedder {name!r}; known: {', '.join(EMBEDDERS)}"
        raise ConfigError(msg)
    return SentenceEncoder(EMBEDDERS[name])


class EmbeddingStore:
    """Document vectors on disk, keyed by the encoder and the exact texts embedded."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, enc: Encoder, texts: Sequence[str]) -> Path:
        digest = hashlib.sha256()
        for text in texts:
            digest.update(text.encode())
            digest.update(b"\x00")
        return self.root / enc.name / f"{digest.hexdigest()[:24]}.npy"

    def documents(self, enc: Encoder, texts: Sequence[str]) -> Vectors:
        path = self._path(enc, texts)
        if path.exists():
            cached: Vectors = np.load(path)
            if cached.shape[0] == len(texts):
                return cached
        vectors = enc.documents(texts)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.npy")
        np.save(tmp, vectors)
        tmp.replace(path)
        return vectors


def top_k(query: Vectors, docs: Vectors, k: int) -> list[tuple[int, float]]:
    """Cosine similarity of one unit query vector against unit document vectors, best first."""
    if docs.shape[0] == 0:
        return []
    scores = docs @ query.reshape(-1)
    k = min(k, scores.shape[0])
    best = np.argpartition(-scores, k - 1)[:k]
    best = best[np.argsort(-scores[best], kind="stable")]
    return [(int(i), float(scores[i])) for i in best]
