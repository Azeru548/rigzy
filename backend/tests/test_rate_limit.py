"""Shared rate control: burst 1, 8 workers, deterministic proof of the rate ceiling.

These tests use a virtual clock that advances only when the limiter sleeps, so the schedule
is fully determined by the limiter itself — no wall-clock flakiness even with threads.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from backend.config import DEFAULT_BURST, DEFAULT_RATE_PER_SECOND, DEFAULT_WORKERS
from backend.sources.client import ClientConfig, CoinGeckoClient, RateLimiter
from backend.tests.helpers import TEST_API_KEY
from backend.tests.httping import FEED_BODY, json_response, make_client, text_response


class VirtualClock:
    """A clock that only moves when someone sleeps; safe across threads."""

    def __init__(self, start: float = 0.0) -> None:
        self._value = float(start)
        self._lock = threading.Lock()
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        with self._lock:
            return self._value

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.sleeps.append(float(seconds))
            self._value += float(seconds)


def limiter_for(rate: float, burst: float) -> tuple[RateLimiter, VirtualClock]:
    clock = VirtualClock()
    return RateLimiter(rate, burst, clock=clock, sleep=clock.sleep), clock


def test_burst_capacity_is_one_token() -> None:
    """The first call is immediate; the second waits a full interval — no burst allowance."""
    limiter, clock = limiter_for(rate=2.5, burst=1.0)

    limiter.acquire()
    assert clock() == 0.0
    limiter.acquire()

    assert clock() == pytest.approx(1 / 2.5)
    assert clock.sleeps == [pytest.approx(0.4)]


def test_default_burst_is_one_and_workers_stay_at_eight() -> None:
    assert (DEFAULT_BURST, DEFAULT_WORKERS) == (1.0, 8)
    assert DEFAULT_RATE_PER_SECOND == 2.5

    config = ClientConfig(api_key=TEST_API_KEY)
    assert (config.burst, config.workers) == (1.0, 8)


def test_client_wires_one_shared_limiter_with_eight_workers(db: sqlite3.Connection) -> None:
    client = CoinGeckoClient(ClientConfig(api_key=TEST_API_KEY), db)
    try:
        assert isinstance(client._limiter, RateLimiter)
        assert (client._limiter.rate, client._limiter.burst) == (2.5, 1.0)
        # BoundedSemaphore exposes no public value; _value is the remaining permit count.
        assert client._workers._value == 8
    finally:
        client.close()


def test_concurrent_workers_cannot_exceed_the_shared_rate() -> None:
    """16 acquisitions across 8 threads: consecutive grants are >= 1/rate apart.

    With burst 1 no two tokens can ever be handed out at the same instant, so the ordered
    grant timestamps are spaced by at least one interval however the threads interleave.
    """
    rate = 5.0
    limiter, clock = limiter_for(rate=rate, burst=1.0)
    per_thread, thread_count = 2, 8
    grants: list[float] = []
    grants_lock = threading.Lock()
    start = threading.Barrier(thread_count)

    def worker() -> None:
        start.wait(timeout=5)
        for _ in range(per_thread):
            limiter.acquire()
            with grants_lock:
                grants.append(clock())

    threads = [threading.Thread(target=worker) for _ in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    total = per_thread * thread_count
    assert len(grants) == total
    grants.sort()
    interval = 1 / rate
    gaps = [b - a for a, b in zip(grants, grants[1:])]
    assert min(gaps) >= interval - 1e-9, gaps
    # 16 grants cannot have happened sooner than 15 intervals of virtual time.
    assert grants[-1] >= (total - 1) * interval - 1e-9


def test_first_acquisition_never_waits_with_burst_one() -> None:
    limiter, clock = limiter_for(rate=2.5, burst=1.0)
    limiter.acquire()
    assert clock.sleeps == []


def test_retries_use_the_same_limiter(db: sqlite3.Connection) -> None:
    """Every attempt (including the retry) is throttled by the one shared limiter."""
    clock_at: list[float] = []
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        if len(calls) == 1:
            return text_response("boom", 500)
        return json_response(FEED_BODY)

    client = make_client(db, handler, rate_per_second=2.0, burst=1.0)
    limiter = client._limiter
    real_acquire = limiter.acquire

    def spy() -> None:
        clock_at.append(client._monotonic())
        real_acquire()

    limiter.acquire = spy  # type: ignore[method-assign]
    try:
        client.get("new_pools", params={"page": "1", "include": "base_token,quote_token,dex"})
    finally:
        del limiter.acquire

    assert len(clock_at) == 2  # attempt 1 and the retry both went through the limiter
    assert len(calls) == 2


def test_429_cooldown_is_set_on_the_same_limiter(db: sqlite3.Connection) -> None:
    """A 429 pause holds the shared limiter, not a private timer."""
    clock_at: list[float] = []
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        if len(calls) == 1:
            return text_response("slow down", 429, headers={"Retry-After": "5"})
        return json_response(FEED_BODY)

    client = make_client(db, handler, rate_per_second=2.0, burst=1.0)
    limiter = client._limiter
    paused: list[float] = []
    real_pause = limiter.pause

    def pause_spy(seconds: float) -> None:
        paused.append(seconds)
        real_pause(seconds)

    real_acquire = limiter.acquire

    def acquire_spy() -> None:
        clock_at.append(client._monotonic())
        real_acquire()

    limiter.pause = pause_spy  # type: ignore[method-assign]
    limiter.acquire = acquire_spy  # type: ignore[method-assign]
    try:
        client.get("new_pools", params={"page": "1", "include": "base_token,quote_token,dex"})
    finally:
        del limiter.pause
        del limiter.acquire

    assert paused == [5.0]
    assert len(clock_at) == 2
    assert clock_at[1] - clock_at[0] >= 5.0
