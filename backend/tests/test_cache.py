"""Cache behaviour: TTLs, immutability, invalidation and single-flight."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.errors import MalformedResponse, ServerError
from backend.tests.helpers import DAY, HOUR, LAUNCH_HOUR, MINT, POOL
from backend.tests.httping import (
    FEED_BODY,
    FakeClock,
    SleepRecorder,
    json_response,
    make_client,
    ohlcv_body,
    text_response,
)


def requests_in_cache(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM http_cache").fetchall()


def test_second_identical_request_is_served_from_cache(db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(FEED_BODY)

    client = make_client(db, handler)
    first = CoinGeckoOnchain(client).new_pools()
    second = CoinGeckoOnchain(client).new_pools()

    assert len(calls) == 1
    assert first.response is not None and first.response.cache_hit is False
    assert second.response is not None and second.response.cache_hit is True
    assert [i["attributes"]["address"] for i in second.items] == [POOL, "pool-2"]

    rows = db.execute("SELECT cache_hit, credits_assumed, attempt FROM api_request ORDER BY id").fetchall()
    assert [(r["cache_hit"], r["credits_assumed"], r["attempt"]) for r in rows] == [
        (0, 1, 1),
        (1, 0, 1),
    ]


def test_feed_entries_expire_after_two_minutes(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).new_pools()
    clock.advance(119)
    CoinGeckoOnchain(client).new_pools()
    assert len(calls) == 1

    clock.advance(2)
    CoinGeckoOnchain(client).new_pools()
    assert len(calls) == 2


def test_token_pool_lists_live_for_six_hours(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).token_pools(MINT)
    clock.advance(6 * HOUR - 1)
    CoinGeckoOnchain(client).token_pools(MINT)
    assert len(calls) == 1

    clock.advance(2)
    CoinGeckoOnchain(client).token_pools(MINT)
    assert len(calls) == 2


def test_closed_bucket_series_is_immutable(db: sqlite3.Connection) -> None:
    """AC16: a repeat of a fully closed OHLCV response costs zero calls, forever."""
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(ohlcv_body(LAUNCH_HOUR, buckets=3))

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)

    clock.advance(30 * DAY)
    again = CoinGeckoOnchain(client).pool_ohlcv(POOL)

    assert len(calls) == 1
    assert again.response is not None and again.response.cache_hit is True
    assert requests_in_cache(db)[0]["immutable"] == 1


def test_immutable_rows_are_never_overwritten(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    body = ohlcv_body(LAUNCH_HOUR, buckets=3)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(body)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    first = CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert first.response is not None
    key = first.response.cache_key

    # A later write for the same key must be ignored: the closed series is authoritative.
    changed = ohlcv_body(LAUNCH_HOUR, buckets=3)
    changed["data"]["attributes"]["ohlcv_list"][0][4] = 999.0
    client._cache_store(key, "pool_ohlcv", first.response.path, {}, 200, changed)

    row = db.execute("SELECT body, immutable FROM http_cache WHERE cache_key = ?", (key,)).fetchone()
    assert row["immutable"] == 1
    assert "999" not in row["body"]

    clock.advance(DAY)
    series = CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert series.candles[0].close != 999.0
    assert len(calls) == 1


def test_open_bucket_series_is_refetched_after_a_minute(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        # newest bucket is the current hour, so the response contains an open bucket
        return json_response(ohlcv_body(int(clock()), buckets=1))

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert requests_in_cache(db)[0]["immutable"] == 0

    clock.advance(59)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert len(calls) == 1

    clock.advance(2)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert len(calls) == 2


def test_error_responses_are_never_cached(db: sqlite3.Connection) -> None:
    client = make_client(db, lambda request: text_response("boom", 500))
    with pytest.raises(ServerError):
        CoinGeckoOnchain(client).new_pools()
    assert requests_in_cache(db) == []


def test_empty_series_is_not_cached(db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(ohlcv_body(LAUNCH_HOUR, buckets=0))

    client = make_client(db, handler)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)
    CoinGeckoOnchain(client).pool_ohlcv(POOL)

    assert requests_in_cache(db) == []
    assert len(calls) == 2


def test_pool_detail_is_not_cached(db: sqlite3.Connection) -> None:
    """No TTL rule exists for pool detail in architecture §5.3, so it is always fetched."""
    calls: list[int] = []
    body = {"data": {"id": f"solana_{POOL}", "attributes": {"address": POOL, "name": "X / SOL"}}}

    def handler(request) -> object:
        calls.append(1)
        return json_response(body)

    client = make_client(db, handler)
    CoinGeckoOnchain(client).pool_detail(POOL)
    CoinGeckoOnchain(client).pool_detail(POOL)

    assert len(calls) == 2
    assert requests_in_cache(db) == []


def test_different_params_use_different_cache_keys(db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return json_response(FEED_BODY)

    client = make_client(db, handler)
    CoinGeckoOnchain(client).new_pools(page=1)
    CoinGeckoOnchain(client).new_pools(page=2)

    assert len(calls) == 2
    assert len(requests_in_cache(db)) == 2


def test_validation_failure_drops_the_cached_body(db: sqlite3.Connection) -> None:
    body = {"data": [{"id": "x"}]}  # item without attributes
    client = make_client(db, lambda request: json_response(body))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).new_pools()
    assert requests_in_cache(db) == []


def test_concurrent_identical_requests_make_one_call(thread_db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        time.sleep(0.05)
        return json_response(FEED_BODY)

    client = make_client(thread_db, handler)
    gate = threading.Barrier(4)
    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            gate.wait(timeout=5)
            page = CoinGeckoOnchain(client).new_pools()
            results.append(page.items[0]["attributes"]["address"])
        except BaseException as exc:  # pragma: no cover - surfaced by the assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert len(results) == 4
    assert len(calls) == 1
    rows = thread_db.execute("SELECT cache_hit FROM api_request").fetchall()
    assert sum(1 for r in rows if r["cache_hit"] == 0) == 1
    assert sum(1 for r in rows if r["cache_hit"] == 1) == 3

