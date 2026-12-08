"""HTTP helpers for the M1 tests: fake clock, sleep recorder, mocked transport.

Every test runs the real client against ``httpx.MockTransport``, so throttling, retries,
the ledger and the cache are all exercised; only the network is replaced.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable

import httpx

from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.tests.helpers import HOUR, LAUNCH_HOUR, POOL, TEST_API_KEY, MINT

FEED_BODY = {
    "data": [
        {
            "id": f"solana_{POOL}",
            "type": "pool",
            "attributes": {
                "address": POOL,
                "name": "Jesus / SOL",
                "pool_created_at": "2026-12-04T00:13:20Z",
                "reserve_in_usd": "41230.5",
            },
        },
        {
            "id": "solana_pool-2",
            "type": "pool",
            "attributes": {"address": "pool-2", "name": "Blip / SOL"},
        },
    ],
    "meta": {"page": 1},
}


def ohlcv_body(ts: int, buckets: int = 3, step: int = HOUR) -> dict:
    rows = [
        [ts + i * step, 0.0000012, 0.0000015, 0.0000011, 0.0000013, 100.0 + i]
        for i in range(buckets)
    ]
    return {"data": {"id": "x", "type": "ohlcv_request_response",
                     "attributes": {"ohlcv_list": rows}}}


class FakeClock:
    """Deterministic wall clock; ``sleep`` advances it so TTLs can be tested."""

    def __init__(self, start: int = LAUNCH_HOUR + 8 * HOUR) -> None:
        self.value = float(start)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class SleepRecorder:
    """Records requested sleeps instead of waiting (and advances the fake clock)."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.calls: list[float] = []
        self._clock = clock

    def __call__(self, seconds: float) -> None:
        self.calls.append(float(seconds))
        if self._clock is not None:
            self._clock.advance(seconds)

    def total(self) -> float:
        return sum(self.calls)


def make_client(
    connection: sqlite3.Connection,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    clock: FakeClock | None = None,
    sleep: SleepRecorder | None = None,
    run_id: str | None = None,
    **overrides,
) -> CoinGeckoClient:
    """Build a client wired to a mocked transport and a fake clock."""
    clock = clock or FakeClock()
    sleep = sleep or SleepRecorder(clock)
    settings = dict(
        api_key=TEST_API_KEY,
        rate_per_second=1000.0,
        burst=100.0,
        hour_cap=1200,
        day_cap=12000,
    )
    settings.update(overrides)
    config = ClientConfig(**settings)
    return CoinGeckoClient(
        config,
        connection,
        transport=httpx.MockTransport(handler),
        clock=clock,
        monotonic=clock,
        sleep=sleep,
        run_id=run_id,
    )


def json_response(payload: dict, status: int = 200, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(
        status, content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json", **(headers or {})},
    )


def text_response(text: str, status: int, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, text=text, headers=headers or {})


def seed_request(conn: sqlite3.Connection, *, at: int, cache_hit: int = 0, status: int = 200) -> None:
    """Insert a ledger row without going through the client (budget tests)."""
    conn.execute(
        "INSERT INTO api_request (endpoint, path, http_status, latency_ms, attempt, cache_hit,"
        " credits_assumed, requested_at) VALUES ('new_pools', 'networks/solana/new_pools',"
        " ?, 100, 1, ?, ?, ?)",
        (status, cache_hit, 1 - cache_hit, at),
    )


__all__ = [
    "FEED_BODY",
    "FakeClock",
    "SleepRecorder",
    "make_client",
    "json_response",
    "text_response",
    "ohlcv_body",
    "seed_request",
    "MINT",
]
