"""Client-side rate limiting for SEC's fair-access policy (at most 10 requests/second)."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


class RateLimiter:
    """Spaces calls so that no one-second window holds more than `rate` of them.

    Each call reserves the next free slot, `1 / rate` seconds after the previous one. This is a
    token bucket with capacity 1. Allowing bursts would be unsafe: a bucket of capacity C lets
    C + rate calls through within a single second, and SEC's limit is per second.

    The slot is reserved under a lock but the wait happens outside it, so concurrent callers
    queue up in order without holding the lock while sleeping.
    """

    def __init__(
        self, rate: float, *, clock: Clock = time.monotonic, sleep: Sleep = asyncio.sleep
    ) -> None:
        if rate <= 0:
            msg = "rate must be positive"
            raise ValueError(msg)
        self._interval = 1.0 / rate
        self._clock = clock
        self._sleep = sleep
        self._next_slot = -math.inf
        self._lock = asyncio.Lock()

    @property
    def interval(self) -> float:
        return self._interval

    async def acquire(self) -> None:
        async with self._lock:
            now = self._clock()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
            delay = slot - now
        if delay > 0:
            await self._sleep(delay)
