from __future__ import annotations

import time

import anyio
import pytest

from tieout.sec.ratelimit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def max_in_window(times: list[float], window: float = 1.0) -> int:
    best = 0
    for i, t in enumerate(times):
        best = max(best, sum(1 for u in times[i:] if u < t + window))
    return best


@pytest.mark.anyio
async def test_never_more_than_rate_calls_in_any_second() -> None:
    clock = FakeClock()
    limiter = RateLimiter(8, clock=clock, sleep=clock.sleep)
    stamps = []
    for _ in range(100):
        await limiter.acquire()
        stamps.append(clock.now)
    assert max_in_window(stamps) <= 8
    assert stamps[-1] == pytest.approx(99 / 8)


@pytest.mark.anyio
async def test_no_wait_after_idle_period() -> None:
    clock = FakeClock()
    limiter = RateLimiter(8, clock=clock, sleep=clock.sleep)
    await limiter.acquire()
    clock.now += 5.0
    before = clock.now
    await limiter.acquire()
    assert clock.now == before  # no burst credit is accumulated, but no needless wait either


@pytest.mark.anyio
async def test_concurrent_callers_are_spaced() -> None:
    limiter = RateLimiter(200)
    stamps: list[float] = []

    async def call() -> None:
        await limiter.acquire()
        stamps.append(time.monotonic())

    start = time.monotonic()
    async with anyio.create_task_group() as tg:
        for _ in range(21):
            tg.start_soon(call)
    assert time.monotonic() - start >= 20 / 200 * 0.9
    assert len(stamps) == 21


def test_rejects_non_positive_rate() -> None:
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(0)
