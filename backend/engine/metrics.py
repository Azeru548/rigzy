"""M5 — the launch-relative metric engine (Phase 2 §7), as pure functions.

Every rule here is a direct transcription of §7.2–§7.6. The functions take candles and an
instant, and return a :class:`MetricResult`: a status, a value when (and only when) the status is
``COMPUTED``, the source bucket the value belongs to, a human-readable note, and the components
that make the number auditable.

The three invariants this module exists to protect:

* **A failed request is never a zero.** Failure is a status, not a number — the caller passes
  ``available=False`` and gets ``UNAVAILABLE``.
* **An absent candle is never a zero.** A missing bucket in an otherwise mature series is ``GAP``;
  a present bucket whose volume happens to be ``0`` is real data and counts as zero-volume
  activity, not as missing data.
* **A horizon that has not elapsed is never computed.** Each gate is expressed against ``now``
  (``now < launch_ts + horizon + one bucket``), so no 7d value can exist before the 7d bucket has
  closed — regardless of how many candles a response happened to contain.

Timestamps are UTC epoch seconds throughout. ``bucket_ts`` on a result is the *source* bucket the
value refers to; retrieval and computation times are the caller's business.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol, Sequence

HOUR = 3600
DAY = 86400

#: ``horizon label`` -> seconds after launch (spec §7.2).
PRICE_HORIZONS: tuple[tuple[str, int], ...] = (
    ("1h", HOUR),
    ("6h", 6 * HOUR),
    ("24h", 24 * HOUR),
    ("7d", 168 * HOUR),
)

#: An entry price at or below this is not a basis (spec §7.2).
MIN_ENTRY_BASIS = 1e-8

#: Token-vs-pool hourly closes further apart than this make the series scope switch (spec §7.6).
MISMATCH_TOLERANCE = 0.01

#: Inactivity needs at least this many hours before it means anything (spec §7.4).
INACTIVITY_MIN_BUCKETS = 12

#: ... and at least this share of the buckets the window should contain (spec §7.4).
INACTIVITY_MIN_COVERAGE = 0.9

#: Volume decay compares day+7 with day+1 and needs the day+7 bucket closed (spec §7.3).
VOLUME_DECAY_MIN_AGE = 8 * DAY

#: The days whose volume the decay metric records as components (spec §7.3).
VOLUME_DAYS: tuple[int, ...] = (0, 1, 7, 30)

COMPUTED = "COMPUTED"
NOT_YET_ELAPSED = "NOT_YET_ELAPSED"
INSUFFICIENT_WINDOW = "INSUFFICIENT_WINDOW"
GAP = "GAP"
UNAVAILABLE = "UNAVAILABLE"
UNDEFINED_BASIS = "UNDEFINED_BASIS"
NOT_COMPUTABLE_NO_DAY1_VOLUME = "NOT_COMPUTABLE_NO_DAY1_VOLUME"

STATUSES = (
    COMPUTED,
    NOT_YET_ELAPSED,
    INSUFFICIENT_WINDOW,
    GAP,
    UNAVAILABLE,
    UNDEFINED_BASIS,
    NOT_COMPUTABLE_NO_DAY1_VOLUME,
)


class CandleLike(Protocol):
    """What the engine needs from a candle: a bucket, an open, a close and a volume."""

    ts: int
    open: float | None
    close: float | None
    volume_usd: float | None


@dataclass(frozen=True)
class ObservedCandle:
    """A candle loaded from the ``candle`` table (any field may be absent)."""

    ts: int
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume_usd: float | None = None


@dataclass(frozen=True)
class Component:
    """One auditable input to a metric (``metric_component`` row)."""

    name: str
    value: float
    bucket_ts: int | None = None


@dataclass(frozen=True)
class MetricResult:
    """A status, the value when there is one, and the numbers behind it."""

    status: str
    value: float | None = None
    bucket_ts: int | None = None
    note: str | None = None
    components: tuple[Component, ...] = field(default_factory=tuple)

    @property
    def computed(self) -> bool:
        return self.status == COMPUTED

    def component(self, name: str) -> float | None:
        for item in self.components:
            if item.name == name:
                return item.value
        return None


# --------------------------------------------------------------------------- #
# time buckets
# --------------------------------------------------------------------------- #
def hour_floor(epoch: float) -> int:
    """The start of the UTC hour containing ``epoch``."""
    return int(epoch // HOUR * HOUR)


def day_floor(epoch: float) -> int:
    """The start of the UTC day containing ``epoch``."""
    return int(epoch // DAY * DAY)


def entry_bucket_partial(launch_ts: int) -> bool:
    """True when the launch falls inside an hour bucket rather than on its boundary.

    A token that launches at 14:50 has an entry bucket that began at 14:00, so the recorded open
    covers price action before the token existed. Almost every launch is like this; it is flagged
    (``token_flag.entry_partial_bucket``) rather than adjusted, because shifting the entry would
    silently change what "1h since launch" means.
    """
    return launch_ts % HOUR != 0


def _ordered(candles: Iterable[CandleLike]) -> list[CandleLike]:
    return sorted(candles, key=lambda c: c.ts)


def _candle_at(candles: Sequence[CandleLike], bucket_ts: int) -> CandleLike | None:
    for candle in candles:
        if candle.ts == bucket_ts:
            return candle
    return None


# --------------------------------------------------------------------------- #
# §7.2 price performance
# --------------------------------------------------------------------------- #
def price_change(
    hourly: Sequence[CandleLike],
    *,
    launch_ts: int,
    horizon: int,
    now: int,
    available: bool = True,
) -> MetricResult:
    """Launch-relative price change over ``horizon`` seconds (spec §7.2).

    ``entry`` is the **open of the first hourly candle at or after the launch-hour bucket** and
    ``target`` is the **close of the candle covering** ``launch_ts + horizon``. The gate is
    ``now < launch_ts + horizon + 1h``: until that bucket has closed, the horizon has not elapsed
    and no number exists — which is what makes the 7d maturity rule structural rather than a
    convention.

    Failure and absence stay distinct from zero throughout: ``available=False`` (the request
    failed) is ``UNAVAILABLE``, an absent target bucket is ``GAP``, and a zero-volume candle still
    contributes its close.
    """
    launch_bucket = hour_floor(launch_ts)
    target_ts = launch_ts + horizon

    if now < target_ts + HOUR:
        return MetricResult(
            NOT_YET_ELAPSED,
            note=(
                f"needs {_iso(target_ts + HOUR)} (the {_iso(target_ts)} bucket must close); "
                f"now is {_iso(now)}"
            ),
        )

    if not available:
        return MetricResult(UNAVAILABLE, note="the required series request failed")

    candles = _ordered(hourly)
    if not candles:
        return MetricResult(UNAVAILABLE, note="the series is empty")

    entry = next((c for c in candles if c.ts >= launch_bucket), None)
    if entry is None:
        return MetricResult(
            UNAVAILABLE,
            note=f"no candle at or after the launch bucket {_iso(launch_bucket)}",
        )
    if entry.open is None:
        return MetricResult(UNAVAILABLE, note="the entry candle has no open price")
    if entry.open <= MIN_ENTRY_BASIS:
        return MetricResult(
            UNDEFINED_BASIS,
            note=(
                f"entry open {entry.open!r} at {_iso(entry.ts)} is at or below "
                f"{MIN_ENTRY_BASIS} — no price basis to divide by"
            ),
            components=(Component("entry", float(entry.open), entry.ts),),
        )

    target_bucket = hour_floor(target_ts)
    target = _candle_at(candles, target_bucket)
    components = [Component("entry", float(entry.open), entry.ts)]
    if target is None:
        return MetricResult(
            GAP,
            note=(
                f"the {_iso(target_bucket)} bucket is absent from a series that has "
                f"{len(candles)} candles; treated as missing, not zero"
            ),
            components=tuple(components),
        )
    if target.close is None:
        return MetricResult(
            GAP,
            note=f"the {_iso(target_bucket)} bucket has no close",
            components=tuple(components),
        )

    components.append(Component("target", float(target.close), target_bucket))
    value = float(target.close) / float(entry.open) - 1.0
    return MetricResult(
        COMPUTED,
        value=value,
        bucket_ts=target_bucket,
        note=(
            f"open {entry.open:.10g} at {_iso(entry.ts)} -> close {target.close:.10g} "
            f"at {_iso(target_bucket)} ({horizon // HOUR}h)"
        ),
        components=tuple(components),
    )


def price_changes(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> dict[str, MetricResult]:
    """All four horizons from one series (convenience for the job and the tests)."""
    return {
        label: price_change(
            hourly, launch_ts=launch_ts, horizon=seconds, now=now, available=available
        )
        for label, seconds in PRICE_HORIZONS
    }


# --------------------------------------------------------------------------- #
# §7.3 volume decay
# --------------------------------------------------------------------------- #
def _volume_by_day(daily: Sequence[CandleLike]) -> dict[int, float]:
    """Sum the daily volume of each UTC day, keyed by day index (``epoch // 86400``).

    An absent day is absent from the map — the difference between "no bucket" and "a bucket with
    zero volume" is preserved, because the metric treats them differently.
    """
    totals: dict[int, float] = {}
    for candle in daily:
        volume = candle.volume_usd
        if volume is None:
            continue
        index = int(candle.ts // DAY)
        totals[index] = totals.get(index, 0.0) + float(volume)
    return totals


def volume_decay(
    daily: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """``day+7 / day+1`` volume decay, with day 0 kept out of the ratio (spec §7.3).

    Day 0 is a partial day by construction (the token launched inside it), so including it would
    make the ratio depend on the launch time of day. It is recorded as the ``v0_partial``
    component and never divided by.

    Gates: the day+7 bucket must be closed (``now >= launch_ts + 8d``); a missing day+1 or day+7
    bucket is ``GAP``; ``day+1 == 0`` is ``NOT_COMPUTABLE_NO_DAY1_VOLUME`` (a zero denominator is
    not an infinite decay).
    """
    daily = _ordered(daily)
    day0 = day_floor(launch_ts)
    by_day = _volume_by_day(daily)
    volumes = {index: by_day.get(int(day0 // DAY) + index) for index in VOLUME_DAYS}

    # Components are recorded whenever the bucket exists, whatever the status: they are the
    # evidence for the status, and a later run benefits from seeing what was already known.
    components = tuple(
        Component(f"v{index}{'_partial' if index == 0 else ''}", volumes[index],
                  day0 + index * DAY)
        for index in VOLUME_DAYS
        if volumes[index] is not None
    )

    if now < launch_ts + VOLUME_DECAY_MIN_AGE:
        return MetricResult(
            NOT_YET_ELAPSED,
            note=(
                f"needs {_iso(launch_ts + VOLUME_DECAY_MIN_AGE)} (the day+7 bucket must close); "
                f"now is {_iso(now)}"
            ),
            components=components,
        )
    if not available:
        return MetricResult(UNAVAILABLE, note="the required series request failed",
                            components=components)

    v1, v7 = volumes[1], volumes[7]
    missing = [name for name, value in (("day+1", v1), ("day+7", v7)) if value is None]
    if missing:
        return MetricResult(
            GAP,
            note=f"the {' and '.join(missing)} bucket is absent; treated as missing, not zero",
            components=components,
        )
    if v1 <= 0:
        return MetricResult(
            NOT_COMPUTABLE_NO_DAY1_VOLUME,
            note=f"day+1 volume is {v1:.6g} — there is nothing to decay from",
            components=components,
        )

    bucket = day0 + 7 * DAY
    return MetricResult(
        COMPUTED,
        value=float(v7) / float(v1),
        bucket_ts=bucket,
        note=(
            f"day+7 ${v7:,.2f} / day+1 ${v1:,.2f} over day {_iso(bucket)[:10]}; "
            "day 0 is partial and excluded from the ratio"
        ),
        components=components,
    )


# --------------------------------------------------------------------------- #
# §7.4 observed inactivity
# --------------------------------------------------------------------------- #
def inactivity_24h(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """Share of zero-volume hourly buckets in the first 24 hours (spec §7.4).

    The window is ``[hour_floor(launch_ts), min(launch_ts + 24h, now))``; the expected bucket count
    is what that window should contain in whole hours, so a series with holes cannot pass as
    complete activity. The divisor is the number of buckets the window actually holds, exactly as
    spec §7.4 defines it, which is why a launch inside an hour gives 25 buckets in a 24h window.
    Fewer than 12 expected buckets is ``INSUFFICIENT_WINDOW``; fewer than 90% of the expected
    buckets observed is ``GAP``. A genuinely quiet token is ``COMPUTED`` at ``1.0``.
    """
    start = hour_floor(launch_ts)
    end = min(launch_ts + DAY, now)
    expected = max(0, int((end - start) // HOUR))
    window = [c for c in _ordered(hourly) if start <= c.ts < end]
    observed = len(window)
    zero = sum(1 for c in window if c.volume_usd is not None and c.volume_usd <= 0)

    components = (
        Component("zero_buckets", float(zero), start),
        Component("observed_buckets", float(observed), start),
        Component("expected_buckets", float(expected), start),
    )

    if not available:
        return MetricResult(UNAVAILABLE, note="the required series request failed",
                            components=components)
    if expected < INACTIVITY_MIN_BUCKETS:
        return MetricResult(
            INSUFFICIENT_WINDOW,
            note=(
                f"{expected} hourly buckets in the window so far; at least "
                f"{INACTIVITY_MIN_BUCKETS} are needed"
            ),
            components=components,
        )
    if observed < expected * INACTIVITY_MIN_COVERAGE:
        return MetricResult(
            GAP,
            note=(
                f"{observed} of {expected} expected buckets present "
                f"({observed / expected:.0%} < {INACTIVITY_MIN_COVERAGE:.0%})"
            ),
            components=components,
        )

    return MetricResult(
        COMPUTED,
        value=zero / observed,
        bucket_ts=start,
        note=f"{zero} of {observed} hourly buckets had zero volume in the first 24h",
        components=components,
    )


# --------------------------------------------------------------------------- #
# §7.6 token / pool series agreement
# --------------------------------------------------------------------------- #
def series_mismatch(
    token_hourly: Sequence[CandleLike],
    pool_hourly: Sequence[CandleLike],
    *,
    launch_ts: int,
    now: int,
    tolerance: float = MISMATCH_TOLERANCE,
) -> tuple[bool, float, int | None]:
    """``(exceeded, max_relative_close_difference, bucket)`` over overlapping buckets (spec §7.6).

    Only buckets present in both series with a usable close are compared, so a hole on one side
    cannot masquerade as disagreement. ``launch_ts`` bounds the comparison on the left and ``now``
    drops the still-open bucket. A token with no overlap is not a mismatch — there is nothing to
    compare, and inventing a flag would be a false positive.
    """
    window_start = hour_floor(launch_ts)
    limit = hour_floor(now)  # the current bucket is still open; never compare it
    pool_by_ts = {
        c.ts: c for c in pool_hourly if c.ts >= window_start and c.ts < limit
    }
    worst_delta = 0.0
    worst_bucket: int | None = None
    compared = 0
    for candle in token_hourly:
        if candle.ts < window_start or candle.ts >= limit or candle.close is None:
            continue
        other = pool_by_ts.get(candle.ts)
        if other is None or other.close is None:
            continue
        a, b = float(candle.close), float(other.close)
        scale = max(a, b)
        if scale <= 0:
            continue
        compared += 1
        delta = abs(b - a) / scale
        if delta > worst_delta:
            worst_delta, worst_bucket = delta, candle.ts
    if compared == 0:
        return False, 0.0, None
    return worst_delta > tolerance, worst_delta, worst_bucket


# --------------------------------------------------------------------------- #
# formatting
# --------------------------------------------------------------------------- #
def _iso(epoch: int) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = [
    "COMPUTED",
    "Component",
    "DAY",
    "GAP",
    "HOUR",
    "INACTIVITY_MIN_BUCKETS",
    "INACTIVITY_MIN_COVERAGE",
    "INSUFFICIENT_WINDOW",
    "MISMATCH_TOLERANCE",
    "MIN_ENTRY_BASIS",
    "MetricResult",
    "NOT_COMPUTABLE_NO_DAY1_VOLUME",
    "NOT_YET_ELAPSED",
    "ObservedCandle",
    "PRICE_HORIZONS",
    "STATUSES",
    "UNAVAILABLE",
    "UNDEFINED_BASIS",
    "VOLUME_DAYS",
    "VOLUME_DECAY_MIN_AGE",
    "day_floor",
    "entry_bucket_partial",
    "hour_floor",
    "inactivity_24h",
    "price_change",
    "price_changes",
    "series_mismatch",
    "volume_decay",
]
