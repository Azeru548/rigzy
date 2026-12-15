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

#: P10: a disagreement is only evidence about the two series when they were compared over enough
#: hours. 160 of 257 canonical pools store one or two hourly buckets, because the pool stopped
#: trading after launch; two launch-hour buckets cannot say which series is the better price.
MISMATCH_MIN_OVERLAP = 6

#: P10: and the pool must also cover at least this share of the token's closed buckets.
MISMATCH_POOL_COVERAGE = 0.5

#: Inactivity needs at least this many hours before it means anything (spec §7.4).
INACTIVITY_MIN_BUCKETS = 12

#: ... and at least this share of the buckets the window should contain (spec §7.4).
INACTIVITY_MIN_COVERAGE = 0.9

#: Volume decay compares day+7 with day+1 and needs the day+7 bucket closed (spec §7.3).
VOLUME_DECAY_MIN_AGE = 8 * DAY

#: The days whose volume the decay metric records as components (spec §7.3).
VOLUME_DAYS: tuple[int, ...] = (0, 1, 7, 30)

#: The first closed day after launch: the window for intraday range and volatility (§7.7, §7.8).
INTRADAY_WINDOW = DAY

#: Drawdown and time-to-peak scan at most this much of the observed window (§7.9, §7.10).
EXTREMUM_WINDOW = 7 * DAY

#: Share of the buckets a window should hold that must be present before a value exists.
CANDLE_MIN_COVERAGE = 0.9

#: Floor on the buckets a drawdown/peak window must hold before it means anything.
EXTREMUM_MIN_BUCKETS = 12

#: A standard deviation needs at least this many hourly log returns to mean anything.
VOLATILITY_MIN_RETURNS = 2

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
    """What the engine needs from a candle: a bucket, its prices and its volume."""

    ts: int
    open: float | None
    high: float | None
    low: float | None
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

    ``entry`` is the **open of the candle at the launch-hour bucket itself** and
    ``target`` is the **close of the candle covering** ``launch_ts + horizon``. A later candle is
    never used as the entry: if the launch-hour bucket is absent the result is ``GAP``, because a
    price from hours later is not the price at launch. The gate is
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

    entry = _candle_at(candles, launch_bucket)
    if entry is None:
        return MetricResult(
            GAP,
            note=(
                f"the launch-hour bucket {_iso(launch_bucket)} is absent from a series that has "
                f"{len(candles)} candles; a later candle is never used as the entry price"
            ),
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
) -> tuple[bool, float, int | None, int, int]:
    """``(exceeded, delta, bucket, compared, token_buckets)`` over overlapping buckets (spec §7.6).

    Only buckets present in both series with a usable close are compared, so a hole on one side
    cannot masquerade as disagreement. ``launch_ts`` bounds the comparison on the left and ``now``
    drops the still-open bucket. A token with no overlap is not a mismatch — there is nothing to
    compare, and inventing a flag would be a false positive.

    ``compared`` is how many buckets carried the comparison; ``token_buckets`` is how many closed
    token buckets existed. The pair lets the caller decide whether the pool series covers enough
    of the token series to become the price source (P10).
    """
    window_start = hour_floor(launch_ts)
    limit = hour_floor(now)  # the current bucket is still open; never compare it
    pool_by_ts = {
        c.ts: c for c in pool_hourly if c.ts >= window_start and c.ts < limit
    }
    worst_delta = 0.0
    worst_bucket: int | None = None
    compared = 0
    token_buckets = 0
    for candle in token_hourly:
        if candle.ts < window_start or candle.ts >= limit or candle.close is None:
            continue
        token_buckets += 1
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
        return False, 0.0, None, 0, token_buckets
    return worst_delta > tolerance, worst_delta, worst_bucket, compared, token_buckets


def pool_price_source(*, exceeded: bool, compared: int, token_buckets: int) -> bool:
    """Whether the canonical-pool series should be the price source (spec §7.6, P10 rule).

    A disagreement says the two series differ, not that the pool series is usable. When the pool
    traded for two hours after launch it covers 1-2 buckets of a token series that may run for
    days; switching to it turns every price metric into ``GAP`` even though the token series is
    complete. The mismatch is still recorded and the confidence still drops — only the price
    source stays on the token series until the pool series covers enough of the window.
    """
    if not exceeded:
        return False
    if compared < MISMATCH_MIN_OVERLAP:
        return False
    return compared >= MISMATCH_POOL_COVERAGE * max(1, token_buckets)


# --------------------------------------------------------------------------- #
# §7.7–§7.10 candle-derived analytics (P1)
#
# All four metrics read the ``candle`` rows the observe job already stores. They add no request,
# no endpoint and no credit. Each one has a fixed window, stated in its note, so a value can
# always be traced to the buckets it came from. A missing bucket is never a zero: it lowers the
# coverage, and coverage below the gate is ``GAP``; a window that is too young is a different
# status, so "not enough history yet" is never reported as "bad data".
# --------------------------------------------------------------------------- #
def _entry_open(candles: Sequence[CandleLike], start: int) -> tuple[float | None, int | None]:
    """``(open, bucket)`` of the candle **at** ``start`` itself — the launch-hour entry.

    A candle after ``start`` is not a substitute: ``(None, None)`` means the launch-hour bucket
    is absent; ``(None, start)`` means the bucket exists but has no open price.
    """
    candle = next((c for c in candles if c.ts == start), None)
    if candle is None:
        return None, None
    if candle.open is None:
        return None, candle.ts
    return float(candle.open), candle.ts


def _bucket_counts(observed: int, expected: int) -> tuple[Component, Component]:
    return (
        Component("observed_buckets", float(observed)),
        Component("expected_buckets", float(expected)),
    )


def _coverage_gap(observed: int, expected: int, what: str) -> MetricResult:
    return MetricResult(
        GAP,
        note=(
            f"{observed} of {expected} expected {what} present "
            f"({observed / expected:.0%} < {CANDLE_MIN_COVERAGE:.0%}); treated as missing, not zero"
        ),
    )


def intraday_range(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """Observed high-low range of the first day, relative to the entry open (§7.7).

    ``intraday_range := (max(high) - min(low)) / entry`` over the **24** hourly buckets
    ``[hour_floor(t0), hour_floor(t0) + 24h)``. The end is exclusive on purpose: a bucket that
    starts at ``hour_floor(t0) + 24h`` belongs to day 2, so the window holds 24 bucket starts
    (``+0h … +23h``), not 25. ``entry`` is the same launch-hour open the price metrics use, so the
    number is a multiple of the price a buyer could have paid at launch (``0.35`` means the day
    traded in a range 35% of the entry price wide).

    Gates: the last bucket of the window closes at ``hour_floor(t0) + 24h``, so from that instant
    the window is complete; before it the status is ``NOT_YET_ELAPSED`` (a fact about the clock,
    not about the data). A bucket without a usable high and low counts as unobserved; below
    ``CANDLE_MIN_COVERAGE`` of the 24 expected buckets the result is ``GAP``.
    """
    start = hour_floor(launch_ts)
    end = start + INTRADAY_WINDOW  # exclusive: 24 bucket starts
    expected = INTRADAY_WINDOW // HOUR

    if now < end:
        return MetricResult(
            NOT_YET_ELAPSED,
            note=(
                f"needs {_iso(end)} (the 24 buckets of the first day must close); "
                f"now is {_iso(now)}"
            ),
        )
    if not available:
        return MetricResult(UNAVAILABLE, note="the required series request failed")

    candles = _ordered(hourly)
    if not candles:
        return MetricResult(UNAVAILABLE, note="the series is empty")

    entry, entry_ts = _entry_open(candles, start)
    if entry is None:
        if entry_ts is None:
            return MetricResult(
                GAP,
                note=(
                    f"the launch-hour bucket {_iso(start)} is absent; "
                    "a later candle is never used as the entry price"
                ),
            )
        return MetricResult(UNAVAILABLE, note="the launch-hour candle has no open price")
    if entry <= MIN_ENTRY_BASIS:
        return MetricResult(
            UNDEFINED_BASIS,
            note=(
                f"entry open {entry!r} at {_iso(entry_ts or start)} is at or below "
                f"{MIN_ENTRY_BASIS} — no price basis to divide by"
            ),
            components=(Component("entry", entry, entry_ts),),
        )

    usable = [
        c
        for c in candles
        if start <= c.ts < end
        and c.high is not None
        and c.low is not None
        and c.low > 0.0
        and float(c.high) >= float(c.low)
    ]
    observed = len(usable)
    components = (Component("entry", entry, entry_ts), *_bucket_counts(observed, expected))
    if observed < expected * CANDLE_MIN_COVERAGE:
        gap = _coverage_gap(observed, expected, "hourly buckets with a high and a low")
        return MetricResult(gap.status, note=gap.note, components=components)

    high_candle = max(usable, key=lambda c: float(c.high))
    low_candle = min(usable, key=lambda c: float(c.low))
    high, low = float(high_candle.high), float(low_candle.low)
    return MetricResult(
        COMPUTED,
        value=(high - low) / entry,
        bucket_ts=high_candle.ts,
        note=(
            f"high {high:.10g} at {_iso(high_candle.ts)}, low {low:.10g} at {_iso(low_candle.ts)}, "
            f"entry {entry:.10g}: first 24h, {observed} of {expected} buckets"
        ),
        components=(
            Component("entry", entry, entry_ts),
            Component("high", high, high_candle.ts),
            Component("low", low, low_candle.ts),
            *_bucket_counts(observed, expected),
        ),
    )


def volatility(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """Population standard deviation of hourly log returns over the first day (§7.8).

    ``r_i := ln(close_i / close_i-1)`` for closed buckets that are exactly one hour apart;
    ``volatility := sqrt(sum((r_i - mean(r))^2) / n)``. This is **not annualised** and it is not
    a price forecast: it states how widely the hourly return scattered inside the first day.

    The window is the same 24 closed buckets as the range (``[B(t0), B(t0) + 24h)``), so a full
    first day holds 23 returns between 24 closes. One extra close at ``B(t0) + 24h`` would add a
    24th return and shift the measure; the boundary is therefore excluded and tested.

    A hole in the series breaks the return that spans it, so a hole lowers the return count and
    the result becomes ``GAP`` below the coverage gate. A zero or absent close is skipped for the
    same reason — an absent close is not a zero return.
    """
    start = hour_floor(launch_ts)
    end = start + INTRADAY_WINDOW  # exclusive: 24 bucket starts
    expected = INTRADAY_WINDOW // HOUR
    expected_returns = max(0, expected - 1)

    if now < end:
        return MetricResult(
            NOT_YET_ELAPSED,
            note=(
                f"needs {_iso(end)} (the 24 buckets of the first day must close); "
                f"now is {_iso(now)}"
            ),
        )
    if not available:
        return MetricResult(UNAVAILABLE, note="the required series request failed")

    candles = _ordered(hourly)
    if not candles:
        return MetricResult(UNAVAILABLE, note="the series is empty")

    samples = [
        c
        for c in candles
        if start <= c.ts < end and c.close is not None and float(c.close) > 0.0
    ]
    returns = [
        _log_return(samples[index - 1], samples[index])
        for index in range(1, len(samples))
        if samples[index].ts - samples[index - 1].ts == HOUR
    ]
    returns = [value for value in returns if value is not None]
    observed = len(samples)
    components = _bucket_counts(observed, expected)

    if observed < expected * CANDLE_MIN_COVERAGE:
        gap = _coverage_gap(observed, expected, "hourly buckets with a close")
        return MetricResult(gap.status, note=gap.note, components=components)
    if len(returns) < expected_returns * CANDLE_MIN_COVERAGE:
        gap = _coverage_gap(len(returns), expected_returns, "hourly log returns")
        return MetricResult(gap.status, note=gap.note, components=components)
    if len(returns) < VOLATILITY_MIN_RETURNS:
        return MetricResult(
            INSUFFICIENT_WINDOW,
            note=(
                f"{len(returns)} hourly log returns so far; at least "
                f"{VOLATILITY_MIN_RETURNS} are needed"
            ),
            components=components,
        )

    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / len(returns)
    sigma = variance**0.5
    return MetricResult(
        COMPUTED,
        value=sigma,
        bucket_ts=samples[-1].ts,
        note=(
            f"population standard deviation of {len(returns)} hourly log returns in the first "
            f"day (mean {mean:+.6g}); not annualised, from {observed} of {expected} buckets"
        ),
        components=(
            Component("returns", float(len(returns)), samples[-1].ts),
            Component("mean_return", mean, samples[-1].ts),
            *_bucket_counts(observed, expected),
        ),
    )


def _log_return(previous: CandleLike, current: CandleLike) -> float | None:
    """``ln(current.close / previous.close)``, or ``None`` when a price is unusable."""
    if previous.close is None or current.close is None:
        return None
    a, b = float(previous.close), float(current.close)
    if a <= 0.0 or b <= 0.0:
        return None
    from math import log

    return log(b / a)


def _extremum_samples(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int
) -> tuple[list[CandleLike], int, int, int]:
    """The closed-bucket window shared by drawdown and time-to-peak.

    Returns ``(samples, expected, start, cap)`` for the half-open window
    ``[hour_floor(t0), min(hour_floor(t0) + 7d, one hour after the last closed bucket))``.
    Half-open at both limits, like the first-day window: 7 days is 168 hourly buckets, and a
    bucket that starts at ``hour_floor(t0) + 7d`` belongs to day 8. The current, still-open bucket
    is excluded, so a peak can never move after the fact for the same closed data.
    """
    start = hour_floor(launch_ts)
    last_closed_start = ((now - HOUR) // HOUR) * HOUR
    cap = min(start + EXTREMUM_WINDOW, last_closed_start + HOUR)
    expected = ((cap - start) // HOUR) if cap > start else 0
    samples = [
        c
        for c in _ordered(hourly)
        if start <= c.ts < cap and c.close is not None and float(c.close) > 0.0
    ]
    return samples, expected, start, cap


def max_drawdown(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """Largest peak-to-subsequent-trough decline over the observed window (§7.9).

    Scan the closed hourly closes from launch; keep the highest close seen so far and record
    ``close / peak - 1`` at every later bucket. The value is the smallest such ratio, so it is
    **negative or zero**: ``-0.62`` means a holder who bought the peak lost 62% at the worst
    point that followed it. A peak must precede its trough by construction.

    The window is capped at 168 closed hourly buckets (7 days) and grows until then, so the value
    is the drawdown of the window the note names, not of the token's whole life. Fewer than 12
    closed buckets is
    ``INSUFFICIENT_WINDOW``; coverage below the gate is ``GAP``; a monotonically rising window is
    ``COMPUTED`` at ``0.0`` (no decline was observed — that is a measurement, not a missing one).
    """
    samples, expected, start, cap = _extremum_samples(hourly, launch_ts=launch_ts, now=now)

    if expected < EXTREMUM_MIN_BUCKETS:
        return MetricResult(
            INSUFFICIENT_WINDOW,
            note=(
                f"{expected} closed hourly buckets so far; at least "
                f"{EXTREMUM_MIN_BUCKETS} are needed"
            ),
            components=_bucket_counts(len(samples), expected),
        )
    if not available:
        return MetricResult(
            UNAVAILABLE,
            note="the required series request failed",
            components=_bucket_counts(len(samples), expected),
        )

    components = _bucket_counts(len(samples), expected)
    if len(samples) < expected * CANDLE_MIN_COVERAGE:
        gap = _coverage_gap(len(samples), expected, "hourly buckets with a close")
        return MetricResult(gap.status, note=gap.note, components=components)

    peak = samples[0]
    worst = 0.0
    worst_peak = samples[0]
    worst_trough = samples[0]
    for candle in samples:
        close = float(candle.close)
        if close > float(peak.close):
            peak = candle
        decline = close / float(peak.close) - 1.0
        if decline < worst:
            worst, worst_peak, worst_trough = decline, peak, candle

    window_seconds = max(0, cap - start)
    return MetricResult(
        COMPUTED,
        value=worst,
        bucket_ts=worst_trough.ts,
        note=(
            f"peak {float(worst_peak.close):.10g} at {_iso(worst_peak.ts)} -> trough "
            f"{float(worst_trough.close):.10g} at {_iso(worst_trough.ts)} over "
            f"{window_seconds // HOUR}h ({len(samples)} of {expected} buckets)"
        ),
        components=(
            Component("peak", float(worst_peak.close), worst_peak.ts),
            Component("trough", float(worst_trough.close), worst_trough.ts),
            Component("window_seconds", float(window_seconds), start),
            *_bucket_counts(len(samples), expected),
        ),
    )


def time_to_peak(
    hourly: Sequence[CandleLike], *, launch_ts: int, now: int, available: bool = True
) -> MetricResult:
    """Elapsed seconds from launch to the highest observed close (§7.10).

    ``time_to_peak := bucket_ts(argmax(close)) - t0`` over the same closed window as the
    drawdown, floored at ``0`` (a launch inside the launch hour can make the peak bucket start
    before ``t0``). Ties keep the **earliest** bucket, so the value is deterministic.

    The number is a duration of the observed window, not a prediction of when the token will
    peak: after 168 closed hourly buckets (7 days) it stops changing, and before 12 closed buckets
    it is ``INSUFFICIENT_WINDOW``.
    """
    samples, expected, start, cap = _extremum_samples(hourly, launch_ts=launch_ts, now=now)

    if expected < EXTREMUM_MIN_BUCKETS:
        return MetricResult(
            INSUFFICIENT_WINDOW,
            note=(
                f"{expected} closed hourly buckets so far; at least "
                f"{EXTREMUM_MIN_BUCKETS} are needed"
            ),
            components=_bucket_counts(len(samples), expected),
        )
    if not available:
        return MetricResult(
            UNAVAILABLE,
            note="the required series request failed",
            components=_bucket_counts(len(samples), expected),
        )

    components = _bucket_counts(len(samples), expected)
    if len(samples) < expected * CANDLE_MIN_COVERAGE:
        gap = _coverage_gap(len(samples), expected, "hourly buckets with a close")
        return MetricResult(gap.status, note=gap.note, components=components)

    peak = samples[0]
    for candle in samples:
        if float(candle.close) > float(peak.close):
            peak = candle
    elapsed = max(0, peak.ts - launch_ts)
    window_seconds = max(0, cap - start)
    return MetricResult(
        COMPUTED,
        value=float(elapsed),
        bucket_ts=peak.ts,
        note=(
            f"highest close {float(peak.close):.10g} at {_iso(peak.ts)}, {elapsed}s after "
            f"launch, within a {window_seconds // HOUR}h observed window "
            f"({len(samples)} of {expected} buckets); not a forecast"
        ),
        components=(
            Component("peak", float(peak.close), peak.ts),
            Component("window_seconds", float(window_seconds), start),
            *_bucket_counts(len(samples), expected),
        ),
    )


# --------------------------------------------------------------------------- #
# formatting
# --------------------------------------------------------------------------- #
def _iso(epoch: int) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = [
    "CANDLE_MIN_COVERAGE",
    "COMPUTED",
    "Component",
    "DAY",
    "EXTREMUM_MIN_BUCKETS",
    "EXTREMUM_WINDOW",
    "GAP",
    "HOUR",
    "INACTIVITY_MIN_BUCKETS",
    "INACTIVITY_MIN_COVERAGE",
    "INSUFFICIENT_WINDOW",
    "INTRADAY_WINDOW",
    "MISMATCH_MIN_OVERLAP",
    "MISMATCH_POOL_COVERAGE",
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
    "VOLATILITY_MIN_RETURNS",
    "VOLUME_DAYS",
    "VOLUME_DECAY_MIN_AGE",
    "day_floor",
    "entry_bucket_partial",
    "hour_floor",
    "inactivity_24h",
    "intraday_range",
    "max_drawdown",
    "price_change",
    "pool_price_source",
    "price_changes",
    "series_mismatch",
    "time_to_peak",
    "volatility",
    "volume_decay",
]
