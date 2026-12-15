"""Budget reservation: scheduler soft caps, on-demand access, hard-limit enforcement.

The global hard limits stay 1,200/hour and 12,000/day. Scheduled ingestion stops at its
soft caps (1,140/hour, 11,400/day by default); the remainder is reserved for on-demand
user lookups. These tests use small numbers so the boundary is exact, and they exercise
the real client, the real estimator and the real on-demand route wiring.
"""

from __future__ import annotations

import pytest

from backend.config import (
    DEFAULT_DAY_CAP,
    DEFAULT_HOUR_CAP,
    DEFAULT_SCHEDULER_DAY_CAP,
    DEFAULT_SCHEDULER_HOUR_CAP,
)
from backend.jobs.estimate import estimate_cycle
from backend.sources.client import ClientConfig
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.errors import BudgetExhausted
from backend.tests.helpers import DAY, HOUR, LAUNCH_TS, MINT, POOL, add_pool, add_token
from backend.tests.httping import (
    FEED_BODY,
    FakeClock,
    SleepRecorder,
    json_response,
    make_client,
    seed_request,
)

NOW = LAUNCH_TS + 2 * DAY


def _handler(calls: list):
    def handle(request):
        calls.append(request)
        return json_response(FEED_BODY)

    return handle


def test_default_caps_match_the_reservation() -> None:
    assert (DEFAULT_HOUR_CAP, DEFAULT_DAY_CAP) == (1200, 12000)
    assert (DEFAULT_SCHEDULER_HOUR_CAP, DEFAULT_SCHEDULER_DAY_CAP) == (1140, 11400)
    assert DEFAULT_HOUR_CAP - DEFAULT_SCHEDULER_HOUR_CAP == 60
    assert DEFAULT_DAY_CAP - DEFAULT_SCHEDULER_DAY_CAP == 600


def test_from_env_scheduled_uses_soft_caps_and_ondemand_uses_hard_caps() -> None:
    scheduled = ClientConfig.from_env({"COINGECKO_API_KEY": "k"}, scheduled=True)
    ondemand = ClientConfig.from_env({"COINGECKO_API_KEY": "k"})

    assert scheduled.budget_class == "scheduler"
    assert (scheduled.hour_cap, scheduled.day_cap) == (1200, 12000)
    assert (scheduled.scheduler_hour_cap, scheduled.scheduler_day_cap) == (1140, 11400)

    assert ondemand.budget_class == "ondemand"
    assert ondemand.scheduler_hour_cap is None
    assert ondemand.scheduler_day_cap is None


def test_soft_cap_above_hard_cap_is_clamped() -> None:
    config = ClientConfig.from_env(
        {
            "COINGECKO_API_KEY": "k",
            "BUDGET_HOUR_CAP": "10",
            "BUDGET_DAY_CAP": "100",
            "BUDGET_SCHEDULER_HOUR_CAP": "9999",
            "BUDGET_SCHEDULER_DAY_CAP": "9999",
        },
        scheduled=True,
    )
    assert config.scheduler_hour_cap == 10
    assert config.scheduler_day_cap == 100


def test_scheduler_is_refused_at_soft_cap_but_ondemand_still_calls(db) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    for _ in range(4):
        seed_request(db, at=int(clock()) - 60)

    scheduler_calls: list = []
    scheduler = make_client(
        db,
        _handler(scheduler_calls),
        clock=clock,
        sleep=sleep,
        hour_cap=6,
        day_cap=12000,
        scheduler_hour_cap=4,
        scheduler_day_cap=11400,
        budget_class="scheduler",
    )
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(scheduler).new_pools()
    assert (excinfo.value.count, excinfo.value.cap) == (4, 4)
    assert scheduler_calls == []

    ondemand_calls: list = []
    ondemand = make_client(
        db,
        _handler(ondemand_calls),
        clock=clock,
        sleep=sleep,
        hour_cap=6,
        day_cap=12000,
        budget_class="ondemand",
    )
    page = CoinGeckoOnchain(ondemand).new_pools(page=2)
    assert page.items
    assert len(ondemand_calls) == 1


def test_scheduler_day_soft_cap_reserves_capacity(db) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    # Outside the hour window, inside the day window.
    for _ in range(4):
        seed_request(db, at=int(clock()) - 2 * HOUR)

    scheduler_calls: list = []
    scheduler = make_client(
        db,
        _handler(scheduler_calls),
        clock=clock,
        sleep=sleep,
        hour_cap=1200,
        day_cap=6,
        scheduler_hour_cap=1140,
        scheduler_day_cap=4,
        budget_class="scheduler",
    )
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(scheduler).new_pools()
    assert excinfo.value.window == "day"
    assert (excinfo.value.count, excinfo.value.cap) == (4, 4)
    assert scheduler_calls == []

    ondemand_calls: list = []
    ondemand = make_client(
        db,
        _handler(ondemand_calls),
        clock=clock,
        sleep=sleep,
        hour_cap=1200,
        day_cap=6,
        budget_class="ondemand",
    )
    assert CoinGeckoOnchain(ondemand).new_pools(page=2).items
    assert len(ondemand_calls) == 1


def test_ondemand_is_refused_at_the_global_hard_cap(db) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    for _ in range(6):
        seed_request(db, at=int(clock()) - 60)

    calls: list = []
    ondemand = make_client(
        db,
        _handler(calls),
        clock=clock,
        sleep=sleep,
        hour_cap=6,
        day_cap=12000,
        budget_class="ondemand",
    )
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(ondemand).new_pools()
    assert (excinfo.value.count, excinfo.value.cap) == (6, 6)
    assert calls == []


def test_scheduler_soft_cap_never_exceeds_hard_cap(db) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    for _ in range(6):
        seed_request(db, at=int(clock()) - 60)

    scheduler = make_client(
        db,
        _handler([]),
        clock=clock,
        sleep=sleep,
        hour_cap=6,
        day_cap=12000,
        scheduler_hour_cap=9999,
        scheduler_day_cap=11400,
        budget_class="scheduler",
    )
    assert scheduler.config.scheduler_hour_cap == 6
    with pytest.raises(BudgetExhausted) as excinfo:
        CoinGeckoOnchain(scheduler).new_pools()
    assert excinfo.value.cap == 6


def test_scheduler_coexistence_until_soft_cap_then_ondemand_continues(db) -> None:
    """Scheduler and on-demand share one ledger; reservation is by class, not by counter."""
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    scheduler = make_client(
        db,
        _handler([]),
        clock=clock,
        sleep=sleep,
        hour_cap=10,
        day_cap=12000,
        scheduler_hour_cap=3,
        scheduler_day_cap=11400,
        budget_class="scheduler",
    )
    api = CoinGeckoOnchain(scheduler)
    for page in (1, 2, 3):
        assert api.new_pools(page=page).items
    with pytest.raises(BudgetExhausted):
        api.new_pools(page=4)

    ondemand = make_client(
        db,
        _handler([]),
        clock=clock,
        sleep=sleep,
        hour_cap=10,
        day_cap=12000,
        budget_class="ondemand",
    )
    # Reserved capacity is still there for the user lookup.
    assert CoinGeckoOnchain(ondemand).new_pools(page=5).items


def test_estimate_plans_against_soft_caps(db) -> None:
    add_token(db, MINT, launch_ts=LAUNCH_TS, state="RESOLVED")
    add_pool(db, POOL, mint=MINT, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))

    estimate = estimate_cycle(db, now=NOW, hour_cap=6, day_cap=12000)
    # 5 discovery pages leave room for 0 full observe tokens under a soft cap of 6.
    assert estimate.observe_limit == 0
    assert estimate.fits_budget is True
    assert estimate.hour_cap == 6
    assert estimate.hard_hour_cap == 1200
    assert estimate.day_cap == 12000
    assert estimate.hard_day_cap == 12000

    payload = estimate.as_dict()["budget"]
    assert payload["hard_hour_cap"] == 1200
    assert payload["hard_day_cap"] == 12000


def test_estimate_respects_hard_cap_when_soft_cap_is_raised(db) -> None:
    add_token(db, MINT, launch_ts=LAUNCH_TS, state="RESOLVED")
    add_pool(db, POOL, mint=MINT, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))

    # Soft cap above the hard cap: the hard cap is the binding ceiling.
    estimate = estimate_cycle(
        db, now=NOW, hour_cap=99999, day_cap=12000, hard_hour_cap=6, hard_day_cap=12000
    )
    assert estimate.observe_limit == 0
    assert estimate.hour_cap == 99999
    assert estimate.hard_hour_cap == 6
