"""On-disk cache of every response downloaded from SEC.

Why our own cache instead of an HTTP caching library: SEC sends no useful validators for most
API responses, and what we need is policy, not HTTP semantics. Filing documents under
/Archives are immutable once accepted, so they never expire. The JSON APIs change as companies
file, so they get a TTL. Offline mode serves whatever is cached and never touches the network,
which makes tests, CI and eval re-runs reproducible.

Layout: <root>/<host>/<sha256[:2]>/<sha256>.gz holds the body, and a sibling .json holds the
metadata, including a checksum used to detect corrupted entries.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ValidationError


def utc_now() -> datetime:
    return datetime.now(UTC)


class CacheMeta(BaseModel):
    url: str
    fetched_at: datetime
    status: int
    content_type: str | None
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class CacheEntry:
    body: bytes
    meta: CacheMeta


class DiskCache:
    def __init__(self, root: Path, *, now: Callable[[], datetime] = utc_now) -> None:
        self.root = root
        self._now = now

    def _paths(self, url: str) -> tuple[Path, Path]:
        digest = hashlib.sha256(url.encode()).hexdigest()
        host = urlsplit(url).hostname or "unknown"
        folder = self.root / host / digest[:2]
        return folder / f"{digest}.gz", folder / f"{digest}.json"

    def get(self, url: str, *, max_age: timedelta | None) -> CacheEntry | None:
        """Return the cached entry, or None if absent, stale or corrupted.

        `max_age=None` means the entry never expires.
        """
        body_path, meta_path = self._paths(url)
        try:
            meta = CacheMeta.model_validate_json(meta_path.read_bytes())
            body = gzip.decompress(body_path.read_bytes())
        except (FileNotFoundError, ValidationError, gzip.BadGzipFile, EOFError):
            return None
        if meta.url != url or hashlib.sha256(body).hexdigest() != meta.sha256:
            return None
        if max_age is not None and self._now() - meta.fetched_at > max_age:
            return None
        return CacheEntry(body=body, meta=meta)

    def age(self, entry: CacheEntry) -> timedelta:
        return self._now() - entry.meta.fetched_at

    def put(
        self, url: str, body: bytes, *, status: int = 200, content_type: str | None = None
    ) -> CacheEntry:
        body_path, meta_path = self._paths(url)
        meta = CacheMeta(
            url=url,
            fetched_at=self._now(),
            status=status,
            content_type=content_type,
            sha256=hashlib.sha256(body).hexdigest(),
            size=len(body),
        )
        # mtime=0 keeps the gzip bytes deterministic, so committed fixtures don't churn.
        _atomic_write(body_path, gzip.compress(body, compresslevel=6, mtime=0))
        _atomic_write(meta_path, meta.model_dump_json(indent=2).encode())
        return CacheEntry(body=body, meta=meta)


def _atomic_write(path: Path, data: bytes) -> None:
    """Write via a temp file + rename so a crash never leaves a half-written entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
