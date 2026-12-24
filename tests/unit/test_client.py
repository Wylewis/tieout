from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from tests.helpers import TEST_UA, FakeSec
from tieout.config import Settings
from tieout.errors import (
    ConfigError,
    OfflineCacheMissError,
    SecAccessDeniedError,
    SecHTTPError,
    SecNotFoundError,
)
from tieout.sec.cache import DiskCache
from tieout.sec.client import SecClient, backoff_seconds, retry_after_seconds, ttl_for
from tieout.sec.ratelimit import RateLimiter

URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Assets.json"


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_client(
    tmp_path: Path, handler: httpx.MockTransport, *, ua: str | None = TEST_UA, **kw: object
) -> tuple[SecClient, Sleeps]:
    sleeps = Sleeps()
    settings = Settings(_env_file=None, sec_user_agent=ua, cache_dir=tmp_path)
    kw.setdefault("cache", DiskCache(tmp_path))
    client = SecClient(
        settings,
        transport=handler,
        limiter=RateLimiter(10_000),
        sleep=sleeps,
        **kw,  # type: ignore[arg-type]
    )
    return client, sleeps


@pytest.mark.anyio
async def test_caches_and_declares_user_agent(tmp_path: Path) -> None:
    sec = FakeSec()
    sec.json(URL, {"val": 1.5})
    async with sec.client(tmp_path) as client:
        first = await client.get_json(URL)
        second = await client.get_json(URL)
    assert first == second == {"val": Decimal("1.5")}  # never a binary float
    assert len(sec.requests) == 1
    assert sec.requests[0].headers["User-Agent"] == TEST_UA
    assert "gzip" in sec.requests[0].headers["Accept-Encoding"]


@pytest.mark.anyio
async def test_offline_serves_cache_without_user_agent(tmp_path: Path) -> None:
    DiskCache(tmp_path).put(URL, b"{}")
    settings = Settings(_env_file=None, sec_user_agent=None, cache_dir=tmp_path, offline=True)
    async with SecClient(settings) as client:
        assert await client.get_json(URL) == {}
        with pytest.raises(OfflineCacheMissError):
            await client.get_bytes("https://data.sec.gov/other.json")


@pytest.mark.anyio
async def test_network_requires_user_agent(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(200)), ua=None)
    with pytest.raises(ConfigError, match="SEC_USER_AGENT"):
        await client.get_bytes(URL)


@pytest.mark.parametrize(
    "ua", ["", "TieOut", "nobody@nowhere", "TieOut/0.1 Jane Doe", "Jane jane@example"]
)
def test_malformed_user_agents_are_rejected(ua: str) -> None:
    with pytest.raises(ConfigError):
        Settings(_env_file=None, sec_user_agent=ua).require_user_agent()


def test_rate_above_sec_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="less than or equal to 10"):
        Settings(_env_file=None, sec_max_rps=11)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/x.json",
        "http://data.sec.gov/x.json",
        "https://data.sec.gov.evil.com/x.json",
        "file:///etc/passwd",
    ],
)
async def test_refuses_non_sec_urls(tmp_path: Path, url: str) -> None:
    client, _ = make_client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(ValueError, match="non-SEC"):
        await client.get_bytes(url)


@pytest.mark.anyio
async def test_retries_then_succeeds_honoring_retry_after(tmp_path: Path) -> None:
    responses = iter(
        [
            httpx.Response(503, headers={"Retry-After": "7"}),
            httpx.Response(429),
            httpx.Response(200, content=b"ok"),
        ]
    )
    client, sleeps = make_client(tmp_path, httpx.MockTransport(lambda r: next(responses)))
    assert await client.get_bytes(URL) == b"ok"
    assert sleeps.calls == [7.0, 2.0]  # Retry-After, then exponential backoff for attempt 2
    assert client.network_requests == 3


@pytest.mark.anyio
async def test_gives_up_after_max_attempts(tmp_path: Path) -> None:
    client, sleeps = make_client(
        tmp_path, httpx.MockTransport(lambda r: httpx.Response(502)), max_attempts=3
    )
    with pytest.raises(SecHTTPError) as err:
        await client.get_bytes(URL)
    assert err.value.status == 502
    assert sleeps.calls == [1.0, 2.0]


@pytest.mark.anyio
async def test_transport_errors_are_retried(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, content=b"ok")

    client, _ = make_client(tmp_path, httpx.MockTransport(handler))
    assert await client.get_bytes(URL) == b"ok"

    failing, _ = make_client(
        tmp_path / "b",
        httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))),
        max_attempts=2,
    )
    with pytest.raises(SecHTTPError, match="network error"):
        await failing.get_bytes(URL)


@pytest.mark.anyio
async def test_404_is_not_found_and_not_retried(tmp_path: Path) -> None:
    client, sleeps = make_client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(SecNotFoundError):
        await client.get_bytes(URL)
    assert sleeps.calls == []


@pytest.mark.anyio
async def test_404_is_remembered_for_a_day(tmp_path: Path) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    cache = DiskCache(tmp_path, now=lambda: clock[0])
    client, _ = make_client(
        tmp_path, httpx.MockTransport(lambda r: httpx.Response(404)), cache=cache
    )
    with pytest.raises(SecNotFoundError):
        await client.get_bytes(URL)
    with pytest.raises(SecNotFoundError, match="cached"):
        await client.get_bytes(URL)
    assert client.network_requests == 1

    offline = SecClient(Settings(_env_file=None, cache_dir=tmp_path, offline=True), cache=cache)
    with pytest.raises(SecNotFoundError, match="cached"):
        await offline.get_bytes(URL)

    clock[0] += timedelta(hours=25)
    with pytest.raises(SecNotFoundError):
        await client.get_bytes(URL)
    assert client.network_requests == 2


@pytest.mark.anyio
async def test_pinned_cache_never_expires_and_downloads_only_what_is_missing(
    tmp_path: Path,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    cache = DiskCache(tmp_path, now=lambda: clock[0])
    cache.put(URL, b"old")
    clock[0] += timedelta(days=90)
    settings = Settings(_env_file=None, sec_user_agent=TEST_UA, cache_dir=tmp_path, sec_pinned=True)
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"new"))
    async with SecClient(settings, cache=cache, transport=transport) as client:
        assert await client.get_bytes(URL) == b"old"
        assert client.network_requests == 0
        assert await client.get_bytes("https://data.sec.gov/other.json") == b"new"
        assert client.network_requests == 1


@pytest.mark.anyio
async def test_403_is_not_retried(tmp_path: Path) -> None:
    client, sleeps = make_client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(SecAccessDeniedError, match="10 minutes"):
        await client.get_bytes(URL)
    assert client.network_requests == 1
    assert sleeps.calls == []


@pytest.mark.anyio
async def test_unexpected_status_raises(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(418)))
    with pytest.raises(SecHTTPError, match="418"):
        await client.get_bytes(URL)


def test_ttl_policy() -> None:
    assert ttl_for("https://www.sec.gov/Archives/edgar/data/320193/x/aapl.htm") is None
    assert ttl_for("https://www.sec.gov/files/company_tickers_exchange.json") is not None
    assert ttl_for(URL) is not None


def test_backoff_is_capped() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3, 4, 10)] == [1, 2, 4, 8, 30]


def test_retry_after_parsing() -> None:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    date_header = "Tue, 01 Dec 2026 12:00:20 GMT"
    assert retry_after_seconds(httpx.Response(503, headers={"Retry-After": "3"})) == 3.0
    assert retry_after_seconds(httpx.Response(503, headers={"Retry-After": "600"})) == 60.0
    assert (
        retry_after_seconds(httpx.Response(503, headers={"Retry-After": date_header}), now=now)
        == 20.0
    )
    assert retry_after_seconds(httpx.Response(503, headers={"Retry-After": "soon"})) is None
    assert retry_after_seconds(httpx.Response(503)) is None
