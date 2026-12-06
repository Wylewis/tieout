from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from tieout.sec.cache import DiskCache

URL = "https://data.sec.gov/submissions/CIK0000320193.json"


class Now:
    def __init__(self) -> None:
        self.value = datetime(2026, 12, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value


def test_round_trip(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    cache.put(URL, b'{"a": 1}', content_type="application/json")
    entry = cache.get(URL, max_age=None)
    assert entry is not None
    assert entry.body == b'{"a": 1}'
    assert entry.meta.content_type == "application/json"
    assert entry.meta.size == 8


def test_miss_and_ttl(tmp_path: Path) -> None:
    now = Now()
    cache = DiskCache(tmp_path, now=now)
    assert cache.get(URL, max_age=None) is None
    cache.put(URL, b"x")
    now.value += timedelta(hours=23)
    assert cache.get(URL, max_age=timedelta(hours=24)) is not None
    now.value += timedelta(hours=2)
    assert cache.get(URL, max_age=timedelta(hours=24)) is None
    assert cache.get(URL, max_age=None) is not None  # immutable resources never expire


def test_corrupted_entry_is_a_miss(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    cache.put(URL, b"original")
    body = next(tmp_path.rglob("*.gz"))
    body.write_bytes(b"garbage")
    assert cache.get(URL, max_age=None) is None


def test_checksum_mismatch_is_a_miss(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    entry = cache.put(URL, b"original")
    meta = next(tmp_path.rglob("*.json"))
    meta.write_text(meta.read_text().replace(entry.meta.sha256, "0" * 64))
    assert cache.get(URL, max_age=None) is None


def test_gzip_bytes_are_deterministic(tmp_path: Path) -> None:
    DiskCache(tmp_path / "a").put(URL, b"same body")
    DiskCache(tmp_path / "b").put(URL, b"same body")
    first = next((tmp_path / "a").rglob("*.gz")).read_bytes()
    second = next((tmp_path / "b").rglob("*.gz")).read_bytes()
    assert first == second
