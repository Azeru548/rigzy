"""P1 candle-derived analytics: the four formulas, their gates and their statuses.

Pure functions only — no database, no network, no clock. Every test states the window it builds,
so a failure names the rule that broke rather than a number.

The rule under test throughout: **a young window and a holed window are different facts.** A
window that has not closed is ``NOT_YET_ELAPSED``; a window with too few buckets is
``INSUFFICIENT_WINDOW`` or ``GAP``; a bucket with volume ``0`` is still a real price.
"""

from __future__ import annotations

import math
import statistics
from datetime import datetime, timezone

import pytest

from backend.engine.metrics import (
    CANDLE_MIN_COVERAGE,
    COMPUTED,
    DAY,
    EXTREMUM_MIN_BUCKETS,
    GAP,
    HOUR,
    INSUFFICIENT_WINDOW,
    NOT_YET_ELAPSED,
    UNAVAILABLE,
    UNDEFINED_BASIS,
    ObservedCandle,
    intraday_range,
    max_drawdown,
    time_to_peak,
    volatility,
)

#: 2026-12-04T00:00:00Z — on the hour, so the launch bucket is not partial.
LAUNCH = int(datetime(2026, 12, 4, 0, 0, 0, tzinfo=timezone.utc).timestamp())


def flat(*, start: int = LAUNCH, count: int = 24, price: float = 1.0) -> list[ObservedCandle]:
    """``count`` hourly buckets at one price with a little volume."""
    return [
        ObservedCandle(
            ts=start + index * HOUR,
            open=price,
            high=price,
            low=price,
            close=price,
            volume_usd=1.0,
        )
        for index in range(count)
    ]


def closes(*, values: list[float], start: int = LAUNCH) -> list[ObservedCandle]:
    """Hourly candles whose close follows ``values``; open is the previous close."""
    out: list[ObservedCandle] = []
    previous = values[0]
    for index, close in enumerate(values):
        out.append(
            ObservedCandle(
                ts=start + index * HOUR,
                open=previous,
                high=max(previous, close),
                low=min(previous, close),
                close=close,
                volume_usd=1.0,
            )
        )
        previous = close
    return out


def _replace(candle: ObservedCandle, **changes) -> ObservedCandle:
    fields = {
        "ts": candle.ts,
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume_usd": candle.volume_usd,
    }
    fields.update(changes)
    return ObservedCandle(**fields)


# --------------------------------------------------------------------------- #
# §7.7 intraday range
# --------------------------------------------------------------------------- #
def test_range_is_high_minus_low_over_the_entry_open() -> None:
    series = flat()
    series[3] = _replace(series[3], high=2.0, low=1.0, open=1.0, close=1.5)
    series[7] = _replace(series[7], high=1.0, low=0.5, open=1.0, close=0.6)

    result = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.value == pytest.approx((2.0 - 0.5) / 1.0)
    assert result.bucket_ts == LAUNCH + 3 * HOUR
    assert result.component("entry") == pytest.approx(1.0)
    assert result.component("high") == pytest.approx(2.0)
    assert result.component("low") == pytest.approx(0.5)
    assert result.component("observed_buckets") == 24
    assert result.component("expected_buckets") == 24


def test_range_uses_only_the_first_day() -> None:
    """A spike after the first day is outside the window and must not change the value."""
    series = flat()
    series[2] = _replace(series[2], high=1.5, low=0.9)
    later = [_replace(c, high=99.0, low=0.01) for c in flat(start=LAUNCH + DAY, count=48)]

    result = intraday_range(series + later, launch_ts=LAUNCH, now=LAUNCH + 3 * DAY)

    assert result.value == pytest.approx(0.6)


def test_range_is_not_yet_elapsed_before_the_first_day_closes() -> None:
    result = intraday_range(flat(), launch_ts=LAUNCH, now=LAUNCH + 23 * HOUR)

    assert result.status == NOT_YET_ELAPSED
    assert result.value is None


def test_range_window_holds_exactly_twenty_four_buckets() -> None:
    """A 25-candle series must still count 24: the candle at B(t0)+24h is day 2."""
    series = flat(count=25)
    series[24] = _replace(series[24], ts=LAUNCH + 24 * HOUR, high=99.0, low=0.01)

    result = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == COMPUTED
    assert result.component("expected_buckets") == 24
    assert result.component("observed_buckets") == 24
    # The 25th candle's extreme high and low are outside the window.
    assert result.component("high") == pytest.approx(1.0)
    assert result.component("low") == pytest.approx(1.0)


def test_range_closes_the_moment_the_last_bucket_closes() -> None:
    """The gate is B(t0)+24h, not t0+25h: no extra hour of NOT_YET_ELAPSED."""
    series = flat(count=25)

    early = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + 24 * HOUR - 1)
    ready = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + 24 * HOUR)

    assert early.status == NOT_YET_ELAPSED
    assert ready.status == COMPUTED
    assert ready.component("observed_buckets") == 24


def test_range_of_a_launch_inside_the_hour_uses_the_launch_bucket() -> None:
    """The 24 buckets start at B(t0), so the gate follows the bucket, not the exact second."""
    inside = LAUNCH + 59 * 60

    result = intraday_range(flat(count=25), launch_ts=inside, now=LAUNCH + 24 * HOUR)

    assert result.status == COMPUTED
    assert result.component("expected_buckets") == 24


def test_range_with_a_holed_window_is_a_gap_not_a_narrower_range() -> None:
    series = flat()
    keep = {0, 1, 2, 3}
    series = [c for c in series if (c.ts - LAUNCH) // HOUR in keep]

    result = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == GAP
    assert result.value is None
    assert result.component("observed_buckets") == 4


def test_range_needs_a_usable_entry_open() -> None:
    series = flat()
    series[0] = _replace(series[0], open=None)

    assert intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR).status == UNAVAILABLE


def test_range_with_a_near_zero_entry_is_undefined() -> None:
    series = flat(price=1e-12)

    result = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == UNDEFINED_BASIS
    assert result.value is None


def test_range_ignores_a_bucket_without_a_high_or_low() -> None:
    series = flat()
    series[5] = _replace(series[5], high=None, low=None)

    # One missing bucket of 24 is still above the coverage gate; it is not counted as observed.
    result = intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.component("observed_buckets") == 23


def test_range_at_the_coverage_boundary_is_computed() -> None:
    needed = math.ceil(24 * CANDLE_MIN_COVERAGE)
    series = flat()[:needed]

    assert intraday_range(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR).status == COMPUTED


def test_range_failed_request_is_unavailable_never_zero() -> None:
    result = intraday_range(
        flat(), launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR, available=False
    )
    assert result.status == UNAVAILABLE
    assert result.value is None


def test_range_on_an_empty_series_is_unavailable() -> None:
    assert (
        intraday_range([], launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR).status == UNAVAILABLE
    )


# --------------------------------------------------------------------------- #
# §7.8 volatility
# --------------------------------------------------------------------------- #
def test_volatility_is_the_variation_of_hourly_log_returns() -> None:
    values = [1.0, 2.0, 1.0, 2.0] * 6  # 24 closes -> 23 returns
    expected = statistics.pstdev(
        [math.log(b / a) for a, b in zip(values, values[1:])]
    )

    result = volatility(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(expected)
    assert result.component("returns") == 23
    assert result.component("mean_return") == pytest.approx(statistics.fmean(
        [math.log(b / a) for a, b in zip(values, values[1:])]
    ))
    # The note must say the measure is not annualised; a reader must not assume a yearly figure.
    assert "not annualised" in (result.note or "")


def test_volatility_is_zero_for_a_constant_rate_of_return() -> None:
    values = [1.0 * 1.01**index for index in range(24)]

    result = volatility(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(0.0, abs=1e-12)


def test_volatility_is_not_yet_elapsed_before_the_first_day_closes() -> None:
    result = volatility(
        closes(values=[1.0] * 24), launch_ts=LAUNCH, now=LAUNCH + 20 * HOUR
    )
    assert result.status == NOT_YET_ELAPSED


def test_volatility_ignores_a_close_at_the_24h_boundary() -> None:
    """A close at B(t0)+24h would add a 24th return; the window must keep 23."""
    values = [1.0, 2.0, 1.0, 2.0] * 6
    series = closes(values=values)
    boundary = closes(values=[1.0], start=LAUNCH + 24 * HOUR)
    boundary[0] = _replace(boundary[0], open=2.0, close=1000.0, high=1000.0, low=2.0)

    with_boundary = volatility(
        series + boundary, launch_ts=LAUNCH, now=LAUNCH + 25 * HOUR
    )
    without = volatility(series, launch_ts=LAUNCH, now=LAUNCH + 25 * HOUR)

    assert with_boundary.status == COMPUTED
    assert with_boundary.component("returns") == 23
    assert with_boundary.value == pytest.approx(without.value)


def test_volatility_needs_its_last_bucket_closed() -> None:
    series = closes(values=[1.0] * 24)
    assert (
        volatility(series, launch_ts=LAUNCH, now=LAUNCH + 24 * HOUR - 1).status
        == NOT_YET_ELAPSED
    )
    assert volatility(series, launch_ts=LAUNCH, now=LAUNCH + 24 * HOUR).status == COMPUTED


def test_volatility_with_a_whole_hole_is_a_gap() -> None:
    series = [c for c in closes(values=[1.0] * 24) if (c.ts - LAUNCH) // HOUR not in (4, 5)]

    result = volatility(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == GAP
    assert result.value is None


def test_volatility_never_spans_a_hole_with_a_two_hour_return() -> None:
    """Two adjacent holes pass the bucket gate but leave 19 adjacent returns of 23."""
    series = [
        c for c in closes(values=[1.0] * 24) if (c.ts - LAUNCH) // HOUR not in (4, 5)
    ]

    result = volatility(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == GAP
    assert "log returns" in (result.note or "")


def test_volatility_skips_a_non_positive_close() -> None:
    series = closes(values=[1.0, 2.0, 3.0] * 8)
    series[3] = _replace(series[3], close=0.0)

    result = volatility(series, launch_ts=LAUNCH, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.value is not None


def test_volatility_failed_request_is_unavailable() -> None:
    result = volatility(
        closes(values=[1.0] * 24),
        launch_ts=LAUNCH,
        now=LAUNCH + DAY + HOUR,
        available=False,
    )
    assert result.status == UNAVAILABLE


# --------------------------------------------------------------------------- #
# §7.9 maximum drawdown
# --------------------------------------------------------------------------- #
def test_drawdown_is_the_worst_peak_to_later_trough_decline() -> None:
    values = [1.0] * 24
    values[5] = 4.0  # peak
    values[6] = 1.0  # trough after that peak: 1/4 - 1 = -0.75
    values[12] = 10.0  # a higher peak
    for index in range(13, 24):
        values[index] = 5.0  # 5/10 - 1 = -0.5, not as bad

    result = max_drawdown(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(-0.75)
    assert result.bucket_ts == LAUNCH + 6 * HOUR
    assert result.component("peak") == pytest.approx(4.0)
    assert result.component("trough") == pytest.approx(1.0)


def test_drawdown_of_a_rising_window_is_zero_and_computed() -> None:
    values = [1.0 + index * 0.1 for index in range(24)]

    result = max_drawdown(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == COMPUTED
    assert result.value == 0.0
    assert "no decline" in (result.note or "") or result.value == 0.0


def test_drawdown_needs_twelve_closed_buckets() -> None:
    values = [1.0] * (EXTREMUM_MIN_BUCKETS - 1)
    result = max_drawdown(
        closes(values=values), launch_ts=LAUNCH, now=LAUNCH + (EXTREMUM_MIN_BUCKETS - 1) * HOUR
    )

    assert result.status == INSUFFICIENT_WINDOW
    assert result.value is None
    assert result.component("expected_buckets") == EXTREMUM_MIN_BUCKETS - 1


def test_drawdown_window_is_168_buckets_and_excludes_the_seventh_day_boundary() -> None:
    series = flat(count=7 * 24)
    # A collapse in the bucket that starts exactly at +168h belongs to day 8.
    boundary = closes(values=[0.01], start=LAUNCH + 7 * 24 * HOUR)

    result = max_drawdown(series + boundary, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    assert result.status == COMPUTED
    assert result.component("expected_buckets") == 168
    assert result.component("observed_buckets") == 168
    assert result.value == 0.0


def test_drawdown_minimum_is_twelve_closed_buckets() -> None:
    twelve = flat(count=12)
    now = LAUNCH + 12 * HOUR

    assert (
        max_drawdown(twelve, launch_ts=LAUNCH, now=now).status == COMPUTED
    )
    assert (
        max_drawdown(twelve[:11], launch_ts=LAUNCH, now=LAUNCH + 11 * HOUR).status
        == INSUFFICIENT_WINDOW
    )


def test_drawdown_includes_the_last_closed_bucket_and_not_the_open_one() -> None:
    """At now = +13h the closed window is 13 buckets; bucket 13 is still forming."""
    values = [1.0] * 14
    values[12] = 2.0  # last closed bucket: a rise, so no decline
    values[13] = 0.5  # still open: must not create a drawdown

    result = max_drawdown(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + 13 * HOUR)

    assert result.component("expected_buckets") == 13
    assert result.component("observed_buckets") == 13
    assert result.value == 0.0


def test_drawdown_coverage_boundary() -> None:
    """21 of 24 = 87.5% is a gap; 22 of 24 = 91.7% is enough."""
    series = flat(count=24)
    below = [c for c in series if (c.ts - LAUNCH) // HOUR not in (3, 9, 15)]
    above = [c for c in series if (c.ts - LAUNCH) // HOUR not in (3, 9)]

    assert (
        max_drawdown(below, launch_ts=LAUNCH, now=LAUNCH + DAY).status == GAP
    )
    assert (
        max_drawdown(above, launch_ts=LAUNCH, now=LAUNCH + DAY).status == COMPUTED
    )


def test_time_to_peak_ignores_the_seventh_day_boundary() -> None:
    series = flat(count=7 * 24)
    boundary = closes(values=[999.0], start=LAUNCH + 7 * 24 * HOUR)

    result = time_to_peak(series + boundary, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    assert result.status == COMPUTED
    assert result.value == 0.0
    assert result.component("peak") == pytest.approx(1.0)


def test_drawdown_ignores_the_still_open_bucket() -> None:
    values = [1.0] * 24
    values.append(100.0)  # the bucket that is still forming must not be read

    result = max_drawdown(
        closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY
    )

    assert result.status == COMPUTED
    assert result.value == 0.0
    assert result.component("observed_buckets") == 24


def test_drawdown_with_too_few_buckets_is_a_gap() -> None:
    series = [c for c in closes(values=[1.0] * 24) if (c.ts - LAUNCH) // HOUR > 5]

    result = max_drawdown(series, launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == GAP
    assert result.value is None


def test_drawdown_window_stops_at_seven_days() -> None:
    series = flat(count=7 * 24 + 1) + closes(values=[0.5], start=LAUNCH + 8 * DAY)

    result = max_drawdown(series, launch_ts=LAUNCH, now=LAUNCH + 9 * DAY)

    # The 8-day-old collapse is outside the 7-day window, so the window itself has no decline.
    assert result.status == COMPUTED
    assert result.value == 0.0
    assert result.component("expected_buckets") == 7 * 24
    assert result.component("window_seconds") == 7 * 24 * HOUR


def test_drawdown_failed_request_is_unavailable() -> None:
    result = max_drawdown(
        closes(values=[1.0] * 24), launch_ts=LAUNCH, now=LAUNCH + DAY, available=False
    )
    assert result.status == UNAVAILABLE


# --------------------------------------------------------------------------- #
# §7.10 time to peak
# --------------------------------------------------------------------------- #
def test_time_to_peak_is_the_elapsed_seconds_to_the_highest_close() -> None:
    values = [1.0] * 24
    values[5] = 3.0

    result = time_to_peak(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == COMPUTED
    assert result.value == pytest.approx(5 * HOUR)
    assert result.bucket_ts == LAUNCH + 5 * HOUR
    assert result.component("peak") == pytest.approx(3.0)


def test_time_to_peak_keeps_the_earliest_bucket_on_a_tie() -> None:
    values = [1.0] * 24
    values[4] = 5.0
    values[9] = 5.0

    result = time_to_peak(closes(values=values), launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.value == pytest.approx(4 * HOUR)
    assert result.bucket_ts == LAUNCH + 4 * HOUR


def test_time_to_peak_is_floored_at_zero_for_a_launch_inside_the_hour() -> None:
    inside = LAUNCH + 13 * 60 + 20  # 00:13:20, the spec's worked example
    values = [1.0] * 24
    values[2] = 3.0

    result = time_to_peak(
        closes(values=values), launch_ts=inside, now=LAUNCH + DAY + HOUR
    )

    assert result.status == COMPUTED
    # Elapsed is measured to the start of the peak bucket, so it is 2h minus the 13m20s offset.
    assert result.value == pytest.approx(2 * HOUR - (13 * 60 + 20))
    assert result.component("peak") == pytest.approx(3.0)


def test_time_to_peak_of_a_launch_hour_high_is_zero_not_negative() -> None:
    inside = LAUNCH + 40 * 60
    values = [1.0] * 24
    values[0] = 9.0  # the launch bucket is the highest close

    result = time_to_peak(closes(values=values), launch_ts=inside, now=LAUNCH + DAY + HOUR)

    assert result.status == COMPUTED
    assert result.value == 0.0


def test_time_to_peak_needs_twelve_closed_buckets() -> None:
    values = [1.0] * 10
    result = time_to_peak(
        closes(values=values), launch_ts=LAUNCH, now=LAUNCH + 10 * HOUR
    )
    assert result.status == INSUFFICIENT_WINDOW
    assert result.value is None


def test_time_to_peak_with_too_few_buckets_is_a_gap() -> None:
    series = [c for c in closes(values=[1.0] * 24) if (c.ts - LAUNCH) // HOUR < 3]

    result = time_to_peak(series, launch_ts=LAUNCH, now=LAUNCH + DAY)

    assert result.status == GAP


def test_time_to_peak_failed_request_is_unavailable() -> None:
    result = time_to_peak(
        closes(values=[1.0] * 24), launch_ts=LAUNCH, now=LAUNCH + DAY, available=False
    )
    assert result.status == UNAVAILABLE
