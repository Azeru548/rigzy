"""M5 metric engine tests: the §7 contracts, plus a replay of the Phase 1 evidence.

Pure functions only — no database, no network, no clock. The replay at the bottom re-derives the
Phase 1 cohort table (``data/phase1/coverage.csv``) through the engine.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.engine.metrics import (
    COMPUTED,
    DAY,
    GAP,
    HOUR,
    INSUFFICIENT_WINDOW,
    NOT_COMPUTABLE_NO_DAY1_VOLUME,
    NOT_YET_ELAPSED,
    UNAVAILABLE,
    UNDEFINED_BASIS,
    ObservedCandle,
    day_floor,
    entry_bucket_partial,
    inactivity_24h,
    pool_price_source,
    price_change,
    series_mismatch,
    volume_decay,
)

#: 2026-12-04T00:13:20Z — the spec's worked example launch, inside the 00:00 bucket.
LAUNCH = int(datetime(2026, 12, 4, 0, 13, 20, tzinfo=timezone.utc).timestamp())
LAUNCH_BUCKET = LAUNCH - (LAUNCH % HOUR)
LAUNCH_DAY = day_floor(LAUNCH)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
COVERAGE_CSV = PROJECT_ROOT / "data" / "phase1" / "coverage.csv"


def hours(
    *,
    start: int,
    count: int,
    open_price: float = 1e-6,
    growth: float = 0.01,
    volume: float = 100.0,
    zero_hours: tuple[int, ...] = (),
) -> list[ObservedCandle]:
    """``count`` hourly candles from ``start``, each open at the previous close."""
    out: list[ObservedCandle] = []
    price = open_price
    for index in range(count):
        close = price * (1 + growth)
        out.append(
            ObservedCandle(
                ts=start + index * HOUR,
                open=price,
                high=max(price, close),
                low=min(price, close),
                close=close,
                volume_usd=0.0 if index in zero_hours else volume,
            )
        )
        price = close
    return out


def days(*, start: int, volumes: dict[int, float], count: int = 9) -> list[ObservedCandle]:
    """Daily candles from ``start``; ``volumes`` maps a day offset to its volume."""
    return [
        ObservedCandle(
            ts=start + offset * DAY,
            open=1e-6,
            high=1e-6,
            low=1e-6,
            close=1e-6,
            volume_usd=volumes.get(offset, 0.0),
        )
        for offset in range(count)
    ]


# --------------------------------------------------------------------------- #
# §7.2 price performance
# --------------------------------------------------------------------------- #
def test_price_1h_uses_the_launch_bucket_open_and_the_next_bucket_close():
    series = hours(start=LAUNCH_BUCKET, count=3, open_price=1.0, growth=1.0)
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)

    assert result.status == COMPUTED
    # entry = open of the 00:00 candle (1.0); target = close of the 01:00 candle (1.0 -> 2.0 -> 4.0)
    assert result.value == pytest.approx(3.0)
    assert result.bucket_ts == LAUNCH_BUCKET + HOUR
    assert result.component("entry") == pytest.approx(1.0)
    assert result.component("target") == pytest.approx(4.0)


def test_price_6h_and_24h_pick_their_own_target_buckets():
    series = [
        ObservedCandle(
            ts=LAUNCH_BUCKET + index * HOUR,
            open=1.0,
            high=1.0,
            low=1.0,
            close=1.0 + index,
            volume_usd=10.0,
        )
        for index in range(26)
    ]
    now = LAUNCH + 25 * HOUR

    six = price_change(series, launch_ts=LAUNCH, horizon=6 * HOUR, now=now)
    day = price_change(series, launch_ts=LAUNCH, horizon=24 * HOUR, now=now)

    # close at bucket 06:00 is 7.0 -> (7 / 1) - 1
    assert six.value == pytest.approx(6.0)
    assert six.bucket_ts == LAUNCH_BUCKET + 6 * HOUR
    assert day.value == pytest.approx(24.0)
    assert day.bucket_ts == LAUNCH_BUCKET + 24 * HOUR


def test_price_entry_falls_back_to_the_first_candle_after_the_launch_bucket():
    """The launch bucket can be missing; the entry is then the next one, not nothing."""
    series = hours(start=LAUNCH_BUCKET + HOUR, count=3, open_price=2.0, growth=1.0)
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 3 * HOUR)

    assert result.status == COMPUTED
    assert result.component("entry") == pytest.approx(2.0)
    # entry open 2.0 -> close 4.0 of the bucket that covers launch + 1h
    assert result.bucket_ts == LAUNCH_BUCKET + HOUR
    assert result.value == pytest.approx(1.0)


def test_price_is_not_yet_elapsed_until_the_target_bucket_has_closed():
    series = hours(start=LAUNCH_BUCKET, count=200, open_price=1.0, growth=0.0)

    early = price_change(series, launch_ts=LAUNCH, horizon=7 * DAY, now=LAUNCH + 7 * DAY)
    assert early.status == NOT_YET_ELAPSED
    assert early.value is None and early.bucket_ts is None

    ready = price_change(series, launch_ts=LAUNCH, horizon=7 * DAY, now=LAUNCH + 7 * DAY + HOUR)
    assert ready.status == COMPUTED
    assert ready.bucket_ts == LAUNCH_BUCKET + 7 * DAY


def test_the_7d_gate_wins_over_a_missing_series():
    """A horizon that has not elapsed is a fact about the clock, not about the data."""
    result = price_change(
        [], launch_ts=LAUNCH, horizon=7 * DAY, now=LAUNCH + 3 * DAY, available=False
    )
    assert result.status == NOT_YET_ELAPSED


def test_missing_target_candle_is_a_gap_not_a_zero():
    series = hours(start=LAUNCH_BUCKET, count=1, open_price=1.0, growth=0.0)
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 5 * HOUR)

    assert result.status == GAP
    assert result.value is None
    assert "absent" in (result.note or "")


def test_a_genuine_zero_volume_candle_still_has_a_price():
    series = [
        ObservedCandle(ts=LAUNCH_BUCKET, open=1.0, high=1.0, low=1.0, close=1.0, volume_usd=0.0),
        ObservedCandle(
            ts=LAUNCH_BUCKET + HOUR, open=1.0, high=2.0, low=1.0, close=2.0, volume_usd=0.0
        ),
    ]
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(1.0)


def test_zero_volume_does_not_make_a_price_unavailable():
    series = hours(start=LAUNCH_BUCKET, count=2, open_price=3.0, growth=0.0, zero_hours=(0, 1))
    assert price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR).status == (
        COMPUTED
    )


def test_near_zero_entry_basis_is_undefined_not_infinite():
    series = [
        ObservedCandle(ts=LAUNCH_BUCKET, open=1e-12, close=1e-12, volume_usd=1.0),
        ObservedCandle(ts=LAUNCH_BUCKET + HOUR, open=1e-12, close=1e-11, volume_usd=1.0),
    ]
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)

    assert result.status == UNDEFINED_BASIS
    assert result.value is None
    assert result.component("entry") == pytest.approx(1e-12)


def test_an_entry_at_the_basis_threshold_is_undefined():
    series = [
        ObservedCandle(ts=LAUNCH_BUCKET, open=1e-8, close=1e-8, volume_usd=1.0),
        ObservedCandle(ts=LAUNCH_BUCKET + HOUR, open=1e-8, close=2e-8, volume_usd=1.0),
    ]
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)
    assert result.status == UNDEFINED_BASIS


def test_a_failed_request_is_unavailable_never_a_zero():
    series = hours(start=LAUNCH_BUCKET, count=5, open_price=1.0, growth=0.1)
    result = price_change(
        series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 5 * HOUR, available=False
    )

    assert result.status == UNAVAILABLE
    assert result.value is None


def test_an_empty_series_is_unavailable():
    result = price_change([], launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 5 * HOUR)
    assert result.status == UNAVAILABLE
    assert "empty" in (result.note or "")


def test_an_entry_candle_without_an_open_is_unavailable():
    series = [
        ObservedCandle(ts=LAUNCH_BUCKET, open=None, close=1.0, volume_usd=1.0),
        ObservedCandle(ts=LAUNCH_BUCKET + HOUR, open=1.0, close=2.0, volume_usd=1.0),
    ]
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)
    assert result.status == UNAVAILABLE


def test_a_target_candle_without_a_close_is_a_gap():
    series = [
        ObservedCandle(ts=LAUNCH_BUCKET, open=1.0, close=1.0, volume_usd=1.0),
        ObservedCandle(ts=LAUNCH_BUCKET + HOUR, open=1.0, close=None, volume_usd=1.0),
    ]
    result = price_change(series, launch_ts=LAUNCH, horizon=HOUR, now=LAUNCH + 2 * HOUR)
    assert result.status == GAP


def test_the_entry_bucket_is_flagged_partial_when_the_launch_is_inside_it():
    assert entry_bucket_partial(LAUNCH) is True
    assert entry_bucket_partial(LAUNCH_BUCKET) is False


# --------------------------------------------------------------------------- #
# §7.3 volume decay
# --------------------------------------------------------------------------- #
def test_volume_decay_is_day7_over_day1_and_ignores_partial_day0():
    daily = days(start=LAUNCH_DAY, volumes={0: 1_000_000.0, 1: 100.0, 7: 25.0})
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(0.25)
    assert result.bucket_ts == LAUNCH_DAY + 7 * DAY
    assert result.component("v0_partial") == pytest.approx(1_000_000.0)
    assert result.component("v1") == pytest.approx(100.0)
    assert result.component("v7") == pytest.approx(25.0)

    # Day 0 is not in the ratio: changing it cannot change the value.
    louder = days(start=LAUNCH_DAY, volumes={0: 9e12, 1: 100.0, 7: 25.0})
    assert volume_decay(louder, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY).value == pytest.approx(0.25)


def test_volume_decay_day_boundaries_are_utc_days():
    """A candle at 23:00 belongs to its own UTC day, not to the launch day."""
    daily = [
        ObservedCandle(ts=LAUNCH_DAY, close=1e-6, volume_usd=10.0),
        ObservedCandle(ts=LAUNCH_DAY + 23 * HOUR, close=1e-6, volume_usd=5.0),  # still day 0
        ObservedCandle(ts=LAUNCH_DAY + DAY, close=1e-6, volume_usd=100.0),
        ObservedCandle(ts=LAUNCH_DAY + 7 * DAY, close=1e-6, volume_usd=50.0),
    ]
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 8 * DAY)

    assert result.component("v0_partial") == pytest.approx(15.0)
    assert result.value == pytest.approx(0.5)


def test_volume_decay_with_zero_day1_is_not_computable():
    daily = days(start=LAUNCH_DAY, volumes={0: 500.0, 1: 0.0, 7: 40.0})
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    assert result.status == NOT_COMPUTABLE_NO_DAY1_VOLUME
    assert result.value is None


def test_a_missing_day1_bucket_is_a_gap_not_zero_day1_volume():
    daily = days(start=LAUNCH_DAY, volumes={0: 500.0, 1: 10.0, 7: 40.0})
    daily = [c for c in daily if c.ts != LAUNCH_DAY + DAY]
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    assert result.status == GAP
    assert "day+1" in (result.note or "")


def test_a_measured_zero_day1_bucket_is_not_a_gap():
    """An existing bucket with 0 volume is data; only an absent bucket is a gap."""
    daily = [
        ObservedCandle(ts=LAUNCH_DAY + DAY, close=1e-6, volume_usd=0.0),
        ObservedCandle(ts=LAUNCH_DAY + 7 * DAY, close=1e-6, volume_usd=40.0),
    ]
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)
    assert result.status == NOT_COMPUTABLE_NO_DAY1_VOLUME


def test_a_missing_day7_bucket_is_a_gap():
    daily = [ObservedCandle(ts=LAUNCH_DAY + DAY, close=1e-6, volume_usd=10.0)]
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)
    assert result.status == GAP
    assert "day+7" in (result.note or "")


def test_volume_decay_is_not_yet_elapsed_before_the_day7_bucket_closes():
    daily = days(start=LAUNCH_DAY, volumes={0: 10.0, 1: 10.0, 7: 10.0})
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 8 * DAY - 1)

    assert result.status == NOT_YET_ELAPSED
    assert result.value is None
    assert result.component("v1") == pytest.approx(10.0)


def test_volume_decay_records_day30_when_it_exists():
    daily = days(start=LAUNCH_DAY, volumes={1: 10.0, 7: 5.0, 30: 1.0}, count=31)
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 31 * DAY)
    assert result.component("v30") == pytest.approx(1.0)


def test_a_failed_volume_request_is_unavailable():
    daily = days(start=LAUNCH_DAY, volumes={1: 10.0, 7: 5.0})
    result = volume_decay(daily, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY, available=False)
    assert result.status == UNAVAILABLE


# --------------------------------------------------------------------------- #
# §7.4 observed inactivity
# --------------------------------------------------------------------------- #
def test_inactivity_is_the_zero_volume_share_of_the_first_24_hours():
    """The divisor is ``|buckets|`` (§7.4): the window holds 25 buckets when launch is inside an hour."""
    series = hours(start=LAUNCH_BUCKET, count=30, zero_hours=(1, 2, 3, 4, 5, 6))
    result = inactivity_24h(series, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(6 / 25)
    assert result.component("zero_buckets") == 6
    assert result.component("observed_buckets") == 25
    assert result.component("expected_buckets") == 24


def test_inactivity_is_zero_for_a_completely_quiet_token():
    series = hours(start=LAUNCH_BUCKET, count=24, zero_hours=tuple(range(24)))
    result = inactivity_24h(series, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY)
    assert result.status == COMPUTED
    assert result.value == 1.0


def test_inactivity_needs_at_least_twelve_buckets():
    series = hours(start=LAUNCH_BUCKET, count=11)
    result = inactivity_24h(series, launch_ts=LAUNCH, now=LAUNCH + 11 * HOUR)

    assert result.status == INSUFFICIENT_WINDOW
    assert result.value is None
    assert result.component("expected_buckets") == 11


def test_inactivity_requires_ninety_percent_coverage():
    sparse = hours(start=LAUNCH_BUCKET, count=24)
    holes = {LAUNCH_BUCKET + 5 * HOUR, LAUNCH_BUCKET + 9 * HOUR, LAUNCH_BUCKET + 13 * HOUR}
    sparse = [c for c in sparse if c.ts not in holes]
    result = inactivity_24h(sparse, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY)

    assert result.status == GAP
    assert result.component("observed_buckets") == 21
    assert result.component("expected_buckets") == 24


def test_inactivity_above_ninety_percent_coverage_is_computed():
    sparse = hours(start=LAUNCH_BUCKET, count=24)
    holes = {(LAUNCH_BUCKET + 5 * HOUR), (LAUNCH_BUCKET + 9 * HOUR)}
    sparse = [c for c in sparse if c.ts not in holes]
    result = inactivity_24h(sparse, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY)
    assert result.status == COMPUTED
    assert result.component("observed_buckets") == 22


def test_inactivity_window_is_bounded_by_now():
    series = hours(start=LAUNCH_BUCKET, count=6)
    result = inactivity_24h(series, launch_ts=LAUNCH, now=LAUNCH + 6 * HOUR)
    assert result.status == INSUFFICIENT_WINDOW
    assert result.component("expected_buckets") == 6
    assert result.component("observed_buckets") == 6


def test_inactivity_failed_request_is_unavailable():
    series = hours(start=LAUNCH_BUCKET, count=24)
    result = inactivity_24h(series, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY, available=False)
    assert result.status == UNAVAILABLE


# --------------------------------------------------------------------------- #
# §7.6 series mismatch
# --------------------------------------------------------------------------- #
def test_mismatch_below_one_percent_is_not_flagged():
    token = hours(start=LAUNCH_BUCKET, count=24, open_price=1.0, growth=0.0)
    pool = [ObservedCandle(ts=c.ts, close=c.close * 1.005, volume_usd=1.0) for c in token]
    exceeded, delta, _, compared, token_buckets = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + DAY
    )
    assert exceeded is False
    assert delta == pytest.approx(0.005 / 1.005, rel=1e-6)
    assert compared == token_buckets == 24


def test_mismatch_above_one_percent_is_flagged():
    token = hours(start=LAUNCH_BUCKET, count=24, open_price=1.0, growth=0.0)
    pool = [ObservedCandle(ts=c.ts, close=c.close * 1.02, volume_usd=1.0) for c in token]
    exceeded, delta, bucket, compared, token_buckets = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + DAY
    )
    assert exceeded is True
    assert delta > 0.01
    assert bucket is not None
    assert compared == token_buckets == 24
    assert pool_price_source(
        exceeded=exceeded, compared=compared, token_buckets=token_buckets
    ) is True


def test_mismatch_ignores_buckets_that_only_one_side_has():
    token = hours(start=LAUNCH_BUCKET, count=24, open_price=1.0, growth=0.0)
    pool = [ObservedCandle(ts=LAUNCH_BUCKET + DAY, close=99.0, volume_usd=1.0)]
    exceeded, delta, bucket, compared, token_buckets = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + 2 * DAY
    )
    assert exceeded is False
    assert delta == 0.0
    assert bucket is None
    assert compared == 0 and token_buckets == 24


def test_a_two_bucket_pool_series_cannot_become_the_price_source():
    """P10: a pool that traded for two hours is not evidence against a day of token prices."""
    token = hours(start=LAUNCH_BUCKET, count=24, open_price=1.0, growth=0.0)
    pool = [ObservedCandle(ts=c.ts, close=c.close * 1.02, volume_usd=1.0) for c in token[:2]]

    exceeded, _, _, compared, token_buckets = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + DAY
    )

    assert exceeded is True  # the flag is still raised: it is not suppressed
    assert compared == 2 and token_buckets == 24
    assert pool_price_source(
        exceeded=exceeded, compared=compared, token_buckets=token_buckets
    ) is False


def test_a_pool_covering_under_half_the_window_keeps_the_token_source():
    token = hours(start=LAUNCH_BUCKET, count=24, open_price=1.0, growth=0.0)
    pool = [ObservedCandle(ts=c.ts, close=c.close * 1.02, volume_usd=1.0) for c in token[:6]]

    exceeded, _, _, compared, token_buckets = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + DAY
    )

    assert exceeded is True and compared == 6
    assert pool_price_source(
        exceeded=exceeded, compared=compared, token_buckets=token_buckets
    ) is False


def test_mismatch_ignores_the_still_open_bucket():
    token = [ObservedCandle(ts=LAUNCH_BUCKET, open=1.0, close=1.0, volume_usd=1.0)]
    pool = [ObservedCandle(ts=LAUNCH_BUCKET, open=1.0, close=5.0, volume_usd=1.0)]
    exceeded, delta, _, compared, _ = series_mismatch(
        token, pool, launch_ts=LAUNCH, now=LAUNCH + 60
    )
    assert exceeded is False
    assert delta == 0.0
    assert compared == 0


# --------------------------------------------------------------------------- #
# Phase 1 replay
# --------------------------------------------------------------------------- #
def _coverage_rows() -> list[dict]:
    with COVERAGE_CSV.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _epoch(value: str) -> int:
    return int(
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    )


def _fnum(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def test_phase1_evidence_file_is_present():
    assert len(_coverage_rows()) == 60, "phase1 coverage evidence changed"


def test_phase1_price_replay_agrees_within_tolerance():
    """Every recorded price row is reproduced from its recorded entry and target.

    The CSV records ``entry_price_usd`` and the percent change. The engine gets a series built
    from those numbers and must return the same percent (within 1e-4, the CSV's rounding) *and*
    agree on every status — including the ``NOT_YET_ELAPSED`` gate, re-derived from the recorded
    age rather than read from the recorded status.
    """
    checked = 0
    for row in _coverage_rows():
        launch = _epoch(row["created_at"])
        now = launch + int(round(float(row["age_days"]) * DAY))
        entry_price = _fnum(row["entry_price_usd"])
        for label, seconds in (("1h", HOUR), ("6h", 6 * HOUR), ("24h", 24 * HOUR), ("7d", 7 * DAY)):
            expected_status = row[f"price_{label}_status"]
            expected_pct = _fnum(row[f"price_{label}_value"])
            series: list[ObservedCandle] = []
            if entry_price:
                series.append(
                    ObservedCandle(
                        ts=launch - (launch % HOUR),
                        open=entry_price,
                        close=entry_price,
                        volume_usd=1.0,
                    )
                )
                if expected_pct is not None:
                    moment = launch + seconds
                    series.append(
                        ObservedCandle(
                            ts=moment - (moment % HOUR),
                            open=entry_price,
                            close=entry_price * (1 + expected_pct / 100),
                            volume_usd=1.0,
                        )
                    )
            result = price_change(series, launch_ts=launch, horizon=seconds, now=now)
            assert result.status == expected_status, (
                f"{row['symbol']} price_{label} at age {row['age_days']}: "
                f"{result.status} != {expected_status}"
            )
            if expected_status == COMPUTED:
                assert result.value is not None
                assert result.value * 100 == pytest.approx(expected_pct, abs=1e-4)
                checked += 1
    assert checked == 19 + 19 + 17 + 3


def test_phase1_volume_decay_replay_agrees_within_tolerance():
    """The recorded day volumes are re-run through the day bucketing and the ratio."""
    computed = 0
    for row in _coverage_rows():
        launch = _epoch(row["created_at"])
        now = launch + int(round(float(row["age_days"]) * DAY))
        volumes = {
            offset: volume
            for offset, volume in (
                (0, _fnum(row["volume_day0_partial_usd"])),
                (1, _fnum(row["volume_day1_usd"])),
                (7, _fnum(row["volume_day7_usd"])),
            )
            if volume is not None
        }
        daily = days(start=day_floor(launch), volumes=volumes)
        result = volume_decay(daily, launch_ts=launch, now=now)
        assert result.status == row["volume_decay_status"], (
            f"{row['symbol']} decay at age {row['age_days']}: "
            f"{result.status} != {row['volume_decay_status']}"
        )
        if row["volume_decay_status"] == COMPUTED:
            assert result.value == pytest.approx(_fnum(row["volume_decay_value"]), abs=1e-4)
            computed += 1
    assert computed == 3


def test_phase1_inactivity_replay_agrees_within_tolerance():
    """``observed``/``expected`` buckets are rebuilt and the zero share is recomputed."""
    computed = 0
    for row in _coverage_rows():
        launch = _epoch(row["created_at"])
        offset = launch % HOUR
        start = launch - offset
        expected = int(row["inactivity_24h_hours_expected"])
        observed = int(row["inactivity_24h_hours_observed"])
        zero = (
            int(round(float(row["inactivity_24h_value"]) * observed))
            if row["inactivity_24h_status"] == COMPUTED
            else 0
        )
        series = [
            ObservedCandle(
                ts=start + index * HOUR,
                open=1e-6,
                close=1e-6,
                volume_usd=0.0 if index < zero else 1.0,
            )
            for index in range(observed)
        ]
        # `now` chosen so the engine's expected count is the recorded one.
        now = (
            launch + DAY
            if expected >= 24
            else start + expected * HOUR + offset
        )
        result = inactivity_24h(series, launch_ts=launch, now=now)
        assert result.status == row["inactivity_24h_status"], (
            f"{row['symbol']} inactivity: {result.status} != {row['inactivity_24h_status']}"
        )
        if row["inactivity_24h_status"] == COMPUTED:
            assert result.value == pytest.approx(_fnum(row["inactivity_24h_value"]), abs=1e-4)
            computed += 1
    assert computed == 19
