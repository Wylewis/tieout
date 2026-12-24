"""HTTP client for SEC EDGAR: declared User-Agent, rate limit, retries and an on-disk cache.

Every byte TieOut reads from SEC goes through `SecClient.fetch`, so the fair-access rules are
enforced in exactly one place.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

from tieout.config import Settings
from tieout.errors import (
    OfflineCacheMissError,
    SecAccessDeniedError,
    SecHTTPError,
    SecNotFoundError,
)
from tieout.sec.cache import CacheEntry, DiskCache
from tieout.sec.ratelimit import RateLimiter, Sleep

DATA_HOST = "data.sec.gov"
WWW_HOST = "www.sec.gov"
# Only SEC hosts. Tool arguments can come from an LLM, so the client must never be usable to
# fetch arbitrary URLs (SSRF).
ALLOWED_HOSTS = frozenset({DATA_HOST, WWW_HOST})

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_S = 60.0

# Freshness by kind of resource. /Archives documents are immutable once accepted.
TTL_API = timedelta(hours=24)
TTL_TICKERS = timedelta(days=7)
# A 404 is remembered for a day: a missing frame or concept can appear with the next filings.
# Without it, get_frame would re-ask SEC for every absent alias on every call.
TTL_NOT_FOUND = timedelta(hours=24)


def ttl_for(url: str) -> timedelta | None:
    """How long a cached response stays fresh. None = forever."""
    parts = urlsplit(url)
    if parts.hostname == WWW_HOST and parts.path.startswith("/Archives/"):
        return None
    if parts.hostname == WWW_HOST and parts.path.startswith("/files/"):
        return TTL_TICKERS
    return TTL_API


def backoff_seconds(attempt: int) -> float:
    """Exponential backoff: 1, 2, 4, 8 … seconds, capped at 30."""
    return float(min(2 ** (attempt - 1), 30))


def retry_after_seconds(response: httpx.Response, *, now: datetime | None = None) -> float | None:
    """Parse a Retry-After header (delta-seconds or HTTP date), capped at one minute."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return min(float(value), MAX_RETRY_AFTER_S)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    current = now or datetime.now(UTC)
    return min(max((when - current).total_seconds(), 0.0), MAX_RETRY_AFTER_S)


def _usable(entry: CacheEntry) -> CacheEntry:
    """A cached 404 is a remembered miss: raise it like a fresh one."""
    if entry.meta.status == 404:
        url = entry.meta.url
        raise SecNotFoundError(f"not found on SEC (cached): {url}", url=url, status=404)
    return entry


class SecClient:
    """Async client. Use as `async with SecClient(settings) as sec: ...`."""

    def __init__(
        self,
        settings: Settings,
        *,
        cache: DiskCache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: RateLimiter | None = None,
        sleep: Sleep = asyncio.sleep,
        max_attempts: int = 5,
    ) -> None:
        self.settings = settings
        self.cache = cache or DiskCache(settings.cache_dir)
        self._transport = transport
        self._limiter = limiter or RateLimiter(settings.sec_max_rps)
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._http: httpx.AsyncClient | None = None
        self.network_requests = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def _client(self) -> httpx.AsyncClient:
        # Created lazily: offline runs (tests, CI) never need a User-Agent.
        if self._http is None:
            self._http = httpx.AsyncClient(
                headers={
                    "User-Agent": self.settings.require_user_agent(),
                    "Accept-Encoding": "gzip, deflate",
                },
                timeout=httpx.Timeout(30.0),
                transport=self._transport,
                follow_redirects=False,
            )
        return self._http

    async def fetch(self, url: str) -> CacheEntry:
        """Return the response body for `url`, from cache when fresh, else from SEC."""
        host = urlsplit(url).hostname
        if urlsplit(url).scheme != "https" or host not in ALLOWED_HOSTS:
            msg = f"refusing to fetch non-SEC URL: {url}"
            raise ValueError(msg)

        cached = self.cache.get(url, max_age=None)
        if cached is not None:
            if self.settings.offline or self.settings.sec_pinned:
                return _usable(cached)
            max_age = ttl_for(url) if cached.meta.status == 200 else TTL_NOT_FOUND
            if max_age is None or self.cache.age(cached) <= max_age:
                return _usable(cached)
        elif self.settings.offline:
            raise OfflineCacheMissError(url)
        return await self._download(url)

    async def _download(self, url: str) -> CacheEntry:
        http = self._client()
        for attempt in range(1, self._max_attempts + 1):
            await self._limiter.acquire()
            self.network_requests += 1
            try:
                response = await http.get(url)
            except httpx.TransportError as exc:
                if attempt == self._max_attempts:
                    msg = f"network error after {attempt} attempts: {exc!r}"
                    raise SecHTTPError(msg, url=url) from exc
                await self._sleep(backoff_seconds(attempt))
                continue

            status = response.status_code
            if status == 200:
                return self.cache.put(
                    url,
                    response.content,
                    status=status,
                    content_type=response.headers.get("Content-Type"),
                )
            if status == 404:
                self.cache.put(url, b"", status=404)
                raise SecNotFoundError(f"not found on SEC: {url}", url=url, status=status)
            if status == 403:
                msg = (
                    "SEC returned 403. Either SEC_USER_AGENT is not a real 'Name email' "
                    "declaration, or this IP exceeded 10 requests/second and is blocked until "
                    "its rate stays low for 10 minutes. Not retrying."
                )
                raise SecAccessDeniedError(msg, url=url, status=status)
            if status in RETRYABLE_STATUS and attempt < self._max_attempts:
                delay = retry_after_seconds(response) or backoff_seconds(attempt)
                await self._sleep(delay)
                continue
            raise SecHTTPError(f"SEC returned HTTP {status} for {url}", url=url, status=status)

        msg = "unreachable: retry loop exited without returning"  # pragma: no cover
        raise AssertionError(msg)  # pragma: no cover

    async def get_bytes(self, url: str) -> bytes:
        return (await self.fetch(url)).body

    async def get_json(self, url: str) -> Any:
        """Parse JSON keeping every number exact: floats become Decimal, never binary floats."""
        return json.loads(await self.get_bytes(url), parse_float=Decimal)
