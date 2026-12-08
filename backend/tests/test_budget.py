"""Application-level call budget: 1,200/hour, 12,000/day, fail closed."""

from __future__ import annotations

import sqlite3

import pytest

from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.errors import BudgetExhausted
from backend.tests.helpers import HOUR
from backend.tests.httping import (
    FEED_BODY,
    FakeClock,
    SleepRecorder,
    json_response,
    make_client,
    seed_request,
    text_response,
)


def count_rows(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM api_request").fetchone()[0])


def test_hour_cap_fails_closed_without_calling_the_source(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []
    for _ in range(5):
        seed_request(db, at=int(clock()) - 60)

    client = make_client(
        db,
        lambda request: calls.append(1) or json_response(FEED_BODY),
        clock=clock,
        sleep=sleep,
        hour_cap=5,
    )
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(client).new_pools()

    assert excinfo.value.window == "hour"
    assert (excinfo.value.count, excinfo.value.cap) == (5, 5)
    assert calls == []
    assert count_rows(db) == 5  # a refused call is not recorded as a request


def test_day_cap_fails_closed(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []
    for _ in range(3):
        seed_request(db, at=int(clock()) - 2 * HOUR)  # outside the hour window

    client = make_client(
        db,
        lambda request: calls.append(1) or json_response(FEED_BODY),
        clock=clock,
        sleep=sleep,
        day_cap=3,
    )
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(client).new_pools()

    assert excinfo.value.window == "day"
    assert calls == []


def test_cache_hits_do_not_consume_budget(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    for _ in range(5):
        seed_request(db, at=int(clock()) - 60, cache_hit=1)

    client = make_client(
        db, lambda request: json_response(FEED_BODY), clock=clock, sleep=sleep, hour_cap=1
    )
    page = CoinGeckoOnchain(client).new_pools()
    assert page.items


def test_cached_response_is_still_served_when_the_budget_is_gone(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    client = make_client(
        db,
        lambda request: json_response(FEED_BODY),
        clock=clock,
        sleep=sleep,
        hour_cap=1200,
    )
    CoinGeckoOnchain(client).new_pools()

    for _ in range(1200):
        seed_request(db, at=int(clock()) - 60)

    cached = CoinGeckoOnchain(client).new_pools()
    assert cached.response is not None and cached.response.cache_hit is True


def test_retries_count_against_the_budget(db: sqlite3.Connection) -> None:
    """Two failed attempts exhaust a cap of two: the third attempt must not be sent."""
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request) -> object:
        calls.append(1)
        return text_response("boom", 500)

    client = make_client(db, handler, clock=clock, sleep=sleep, hour_cap=2)
    with pytest.raises(BudgetExhausted):
        CoinGeckoOnchain(client).new_pools()

    assert len(calls) == 2
    assert count_rows(db) == 2


def test_window_is_rolling_not_calendar(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    # five calls made 61 minutes ago are outside the hour window
    for _ in range(5):
        seed_request(db, at=int(clock()) - 61 * 60)

    client = make_client(
        db,
        lambda request: json_response(FEED_BODY),
        clock=clock,
        sleep=sleep,
        hour_cap=5,
        day_cap=12000,
    )
    assert CoinGeckoOnchain(client).new_pools().items


def test_cap_boundary_is_exact(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    for _ in range(4):
        seed_request(db, at=int(clock()) - 60)

    client = make_client(
        db,
        lambda request: json_response(FEED_BODY),
        clock=clock,
        sleep=sleep,
        hour_cap=5,
    )
    # 4 < 5: the fifth call is allowed, and then the cap is reached
    CoinGeckoOnchain(client).new_pools(page=1)
    with pytest.raises(BudgetExhausted):
        CoinGeckoOnchain(client).new_pools(page=2)
