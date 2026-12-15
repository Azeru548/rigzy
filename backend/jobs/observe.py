"""M5 — candle observation acquisition (spec §5, §7).

For each eligible mint this job acquires three series through the verified client and then
computes the launch-relative metrics from what is stored:

====================  ==================================  ==========================
``token_ohlcv`` hour  token-wide hourly OHLCV            price performance (§7.2)
``pool_ohlcv`` hour   canonical-pool hourly OHLCV        inactivity (§7.4), mismatch (§7.6)
``pool_ohlcv`` day    canonical-pool daily OHLCV         volume decay (§7.3)
====================  ==================================  ==========================

Rules that shape the implementation:

* **Bounded, never future-dated.** Every window is clamped to ``now`` (``before_timestamp = min(target, now)``);
  a future timestamp makes the source return a recency-biased slice, which silently corrupts history.
* **Closed buckets are immutable.** A candle whose bucket has ended is written once and never
  overwritten, so a rerun — or a cache miss that re-fetches an old range — cannot rewrite history.
  The open bucket is refreshed in place.
* **Source time is not retrieval time.** ``candle.bucket_ts`` is the source clock; ``retrieved_at``
  is when that body was actually fetched (a cache hit keeps the original fetch time), and
  ``computed_at`` is when the metric was calculated. All three are persisted separately.
* **One transaction per mint.** Candles, metrics, components, flags and the token counters either
  all land or none does, so an interrupted run leaves a resumable database, never a half-observed
  token.
* **Failure is a status, not a number.** A failed or empty response becomes ``UNAVAILABLE``; an
  absent bucket in a mature series becomes ``GAP``; a zero-volume candle is real data.

Canonical-pool scoping: pool series are always the canonical pool, one pool per token, never an
aggregate. ``pool.reserve_usd_current`` is never read — liquidity is not a metric here (spec §7.7).

CLI::

    python -m backend.jobs.observe                        # every due eligible token
    python -m backend.jobs.observe --mint <MINT>          # one mint (repeatable)
    python -m backend.jobs.observe --limit 5 --dry-run    # bounded, no writes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from backend.config import DEFAULT_SCHEDULER_DAY_CAP, DEFAULT_SCHEDULER_HOUR_CAP, db_path
from backend.db.migrate import init_db
from backend.engine.metrics import (
    COMPUTED,
    DAY,
    GAP,
    HOUR,
    PRICE_HORIZONS,
    MetricResult,
    ObservedCandle,
    entry_bucket_partial,
    inactivity_24h,
    intraday_range,
    max_drawdown,
    pool_price_source,
    price_change,
    series_mismatch,
    time_to_peak,
    volatility,
    volume_decay,
)
from backend.jobs.runlog import claim_run_id, ledger_counts
from backend.jobs.runlog import set_flag as _set_flag
from backend.jobs.runlog import tx as _tx
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import Candle, CoinGeckoOnchain, Ohlcv
from backend.sources.endpoints import InvalidIdentifier, validate_identifier
from backend.sources.errors import (
    AuthError,
    BudgetExhausted,
    MissingApiKey,
    SourceError,
)

LOGGER = logging.getLogger("rigzy.observe")

#: Hourly history the metrics need: 7d horizon plus its closing bucket, fetched to 8 days (§5.1).
HOURLY_WINDOW_DAYS = 8

#: Daily history: day+7 decay needs the day+7 bucket, which closes at 8 days; 9 also covers day+8.
DAILY_WINDOW_DAYS = 9

#: The funded observation window: launches older than this are not re-observed by default (§5.2).
DEFAULT_MAX_AGE_DAYS = 8

#: A token this old with no metric rows at all is caught up once (an interrupted earlier run).
DEFAULT_BACKFILL_DAYS = 30

#: Do not re-observe a token more often than this (spec §5.2: one pass per hour per token).
DEFAULT_REFRESH_SECONDS = 55 * 60

#: Backward paging of one series: at most this many extra requests per series (the probe
#: included). The launch window is days, not years, so this is a small, fixed budget.
DEFAULT_MAX_BACKWARD_PAGES = 4

#: Confidence drops one level when the token and pool series disagree (spec §7.6).
_CONFIDENCE_NEXT = {"HIGH": "MEDIUM", "MEDIUM": "LOW", "LOW": "LOW"}

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 3

_OUTCOME_EXIT = {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_FAILED}

WORK_SQL = """
SELECT t.mint, t.launch_ts, t.canonical_pool, t.state, t.identity_confidence, t.last_observed_at,
       t.updated_at,
       CASE WHEN EXISTS (
              SELECT 1 FROM candle c
              WHERE c.series_scope = 'pool' AND c.subject = t.canonical_pool
           ) THEN 1 ELSE 0 END AS has_pool_candles
FROM token t
WHERE t.state IN ('RESOLVED', 'OBSERVING')
  AND t.canonical_pool IS NOT NULL
  AND (
        -- The canonical pool changed after the last observation (resolve bumped
        -- token.updated_at), or the current canonical pool has never been observed.
        -- Either way the token is due at any age, so RAY-like flips cannot strand it.
        (t.last_observed_at IS NOT NULL AND t.updated_at > t.last_observed_at)
        OR NOT EXISTS (
             SELECT 1 FROM candle c
             WHERE c.series_scope = 'pool' AND c.subject = t.canonical_pool
           )
        OR t.launch_ts >= :recent
        OR (
             t.launch_ts >= :backfill
             AND NOT EXISTS (SELECT 1 FROM metric m WHERE m.mint = t.mint)
           )
      )
  AND (t.last_observed_at IS NULL OR t.last_observed_at <= :due
       OR t.updated_at > t.last_observed_at)
ORDER BY (t.launch_ts < :recent) ASC, t.launch_ts DESC, t.mint ASC
"""


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# options and results
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ObserveOptions:
    """What to observe this run."""

    mints: tuple[str, ...] | None = None
    limit: int = 0
    dry_run: bool = False
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    backfill_days: int = DEFAULT_BACKFILL_DAYS
    refresh_seconds: int = DEFAULT_REFRESH_SECONDS
    max_backward_pages: int = DEFAULT_MAX_BACKWARD_PAGES

    def __post_init__(self) -> None:
        if self.limit < 0:
            raise ValueError("limit must be >= 0 (0 means no bound)")
        if self.max_age_days < 1:
            raise ValueError("max_age_days must be >= 1")
        if self.backfill_days < self.max_age_days:
            raise ValueError("backfill_days must be >= max_age_days")
        if self.refresh_seconds < 0:
            raise ValueError("refresh_seconds must be >= 0")
        if self.max_backward_pages < 0:
            raise ValueError("max_backward_pages must be >= 0")
        for mint in self.mints or ():
            validate_identifier(mint, "mint")


@dataclass
class TokenResult:
    """What happened to one token this run."""

    mint: str
    status: str  # observed | observed_partial | failed | not_observed | not_eligible | dry_run
    detail: str | None = None
    metrics: dict[str, str] = field(default_factory=dict)

    def as_report_row(self) -> dict:
        return {
            "mint": self.mint,
            "status": self.status,
            "detail": self.detail,
            "metrics": self.metrics,
        }


@dataclass
class ObserveResult:
    run_id: str
    outcome: str
    started_at: int
    finished_at: int
    dry_run: bool
    counters: dict = field(default_factory=dict)
    tokens: list[TokenResult] = field(default_factory=list)
    error: str | None = None

    @property
    def exit_code(self) -> int:
        return _OUTCOME_EXIT[self.outcome]

    @property
    def summary(self) -> str:
        c = self.counters
        statuses = c.get("statuses", {})
        status_bits = "; ".join(
            f"{key} " + ", ".join(f"{s} {n}" for s, n in sorted(counts.items()))
            for key, counts in sorted(statuses.items())
            if counts
        )
        lines = [
            f"observe {self.run_id}: outcome={self.outcome}"
            + (" (dry-run)" if self.dry_run else ""),
            f"  tokens         {c.get('tokens_observed', 0)} observed,"
            f" {c.get('tokens_partial', 0)} partial,"
            f" {c.get('tokens_failed', 0)} failed of {c.get('tokens_considered', 0)}",
            f"  series         {c.get('series_ok', 0)} ok, {c.get('series_failed', 0)} failed"
            f" of {c.get('series_requested', 0)} requested",
            f"  candles        {c.get('candles_inserted', 0)} new,"
            f" {c.get('candles_updated', 0)} updated,"
            f" {c.get('candles_immutable', 0)} already closed",
            f"  metrics        {c.get('metrics_computed', 0)} computed,"
            f" {c.get('metrics_written', 0)} rows written",
            f"  statuses       {status_bits or '-'}",
            f"  mismatch       {c.get('mismatch_tokens', 0)} token/pool series > 1%"
            f" ({c.get('confidence_reduced', 0)} confidence reduced)",
            f"  api calls      {c.get('api_calls', 0)} (cache hits {c.get('cache_hits', 0)})"
            f" budget={'exhausted' if c.get('budget_exhausted') else 'ok'}",
            f"  duration       {self.finished_at - self.started_at}s",
        ]
        if self.error:
            lines.append(f"  error          {self.error}")
        return "\n".join(lines)

    def to_report(self) -> dict:
        """Sanitized run report: counters and statuses, never the key or a raw body."""
        return {
            "job": "observe",
            "run_id": self.run_id,
            "outcome": self.outcome,
            "dry_run": self.dry_run,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "budget": {"hour_cap": DEFAULT_SCHEDULER_HOUR_CAP, "day_cap": DEFAULT_SCHEDULER_DAY_CAP},
            "counters": self.counters,
            "error": self.error,
            "tokens": [t.as_report_row() for t in self.tokens[:25]],
        }


def make_run_id(started_at: int, options: ObserveOptions) -> str:
    """``observe-<window>-<hash8>``; deterministic per 30-minute window and option set."""
    window = started_at - (started_at % 1800)
    stamp = datetime.fromtimestamp(window, timezone.utc).strftime("%Y%m%dT%H%MZ")
    key = ",".join(options.mints) if options.mints else f"all|{options.limit}"
    digest = hashlib.sha256(f"{key}|{options.max_age_days}".encode("utf-8")).hexdigest()[:8]
    return f"observe-{stamp}-{digest}"


# --------------------------------------------------------------------------- #
# work list
# --------------------------------------------------------------------------- #
def select_work(conn: sqlite3.Connection, options: ObserveOptions, *, now: int) -> list[str]:
    """Mints due for observation: explicit ones, or the due eligible list, bounded by ``limit``."""
    if options.mints is not None:
        return list(dict.fromkeys(options.mints))
    rows = conn.execute(
        WORK_SQL,
        {
            "recent": now - options.max_age_days * DAY,
            "backfill": now - options.backfill_days * DAY,
            "due": now - options.refresh_seconds,
        },
    ).fetchall()
    mints = [row["mint"] for row in rows]
    if options.limit:
        mints = mints[: options.limit]
    return mints


# --------------------------------------------------------------------------- #
# fetching
# --------------------------------------------------------------------------- #
@dataclass
class Series:
    """One acquired series, with the provenance the database needs."""

    scope: str  # token | pool
    subject: str
    timeframe: str  # hour | day
    candles: list[Candle] = field(default_factory=list)
    ok: bool = True
    error: str | None = None
    retrieved_at: int | None = None
    cache_hit: bool = False

    @property
    def width(self) -> int:
        return HOUR if self.timeframe == "hour" else DAY

    def stored(self, *, now: int, start_ts: int) -> list[tuple[Candle, int]]:
        """``(candle, is_closed)`` pairs inside the window; future buckets are never stored."""
        out: list[tuple[Candle, int]] = []
        for candle in self.candles:
            if candle.ts < start_ts or candle.ts > now:
                continue
            out.append((candle, 1 if candle.ts + self.width <= now else 0))
        return out


def _acquire(
    scope: str,
    subject: str,
    timeframe: str,
    call: Callable[..., Ohlcv],
    *,
    now: int,
    **kwargs: object,
) -> Series:
    """Run one series request; a failure becomes ``ok=False`` with a reason, never an exception."""
    series = Series(scope=scope, subject=subject, timeframe=timeframe)
    try:
        body: Ohlcv = call(timeframe=timeframe, **kwargs)
    except BudgetExhausted:
        raise
    except SourceError as exc:
        series.ok = False
        series.error = f"{type(exc).__name__}: {exc}"
        series.retrieved_at = now
        return series
    series.candles = list(body.candles)
    response = body.response
    if response is not None:
        series.retrieved_at = int(response.fetched_at)
        series.cache_hit = bool(response.cache_hit)
    else:  # pragma: no cover - the wrapper always carries its response
        series.retrieved_at = now
    return series


def _acquire_before(
    scope: str,
    subject: str,
    timeframe: str,
    call: Callable[..., Ohlcv],
    *,
    now: int,
    before_timestamp: int,
    start_ts: int,
    max_pages: int,
    **kwargs: object,
) -> Series:
    """One series, paged backwards from ``before_timestamp`` down to ``start_ts``.

    The first request is the normal one. When the series starts **after** ``start_ts``, the
    provider may hold earlier buckets behind a page boundary: one bounded backward probe asks
    for the buckets before the first returned candle. Only when that probe returns earlier
    candles does paging continue, step by step, until ``start_ts`` is reached, a page adds
    nothing new, or ``max_pages`` extra requests have been spent.

    Every page goes through the same client, so the same budget guard, ledger and cache apply.
    A failed page stops paging and keeps what the earlier pages returned.
    """
    series = _acquire(scope, subject, timeframe, call, now=now,
                      before_timestamp=before_timestamp, **kwargs)
    if not series.ok or max_pages <= 0 or not series.candles:
        return series
    earliest = min(c.ts for c in series.candles)
    if earliest <= start_ts:
        return series
    seen = {c.ts for c in series.candles}
    retrieved_at = series.retrieved_at
    for _ in range(max_pages):
        page = _acquire(scope, subject, timeframe, call, now=now,
                        before_timestamp=earliest, **kwargs)
        if not page.ok or not page.candles:
            break
        fresh = [c for c in page.candles if c.ts not in seen and c.ts >= start_ts]
        if not fresh:
            break
        series.candles = sorted(series.candles + fresh, key=lambda c: c.ts)
        seen.update(c.ts for c in fresh)
        retrieved_at = page.retrieved_at or retrieved_at
        earliest = min(seen)
        if earliest <= start_ts:
            break
    series.retrieved_at = retrieved_at or series.retrieved_at
    return series


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def _store_candles(
    conn: sqlite3.Connection,
    series: Series,
    *,
    now: int,
    run_id: str,
    start_ts: int,
    counters: dict,
) -> None:
    """Write one series. A closed bucket is written once and never rewritten."""
    retrieved_at = series.retrieved_at or now
    for candle, is_closed in series.stored(now=now, start_ts=start_ts):
        key = (series.scope, series.subject, series.timeframe, candle.ts)
        existing = conn.execute(
            "SELECT is_closed FROM candle WHERE series_scope = ? AND subject = ?"
            " AND timeframe = ? AND bucket_ts = ?",
            key,
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO candle (series_scope, subject, timeframe, bucket_ts, open, high,"
                " low, close, volume_usd, is_closed, retrieved_at, run_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (*key, candle.open, candle.high, candle.low, candle.close, candle.volume_usd,
                 is_closed, retrieved_at, run_id),
            )
            counters["candles_inserted"] += 1
        elif existing["is_closed"]:
            # Closed-bucket immutability: history is never rewritten by a later fetch.
            counters["candles_immutable"] += 1
        else:
            conn.execute(
                "UPDATE candle SET open = ?, high = ?, low = ?, close = ?, volume_usd = ?,"
                " is_closed = ?, retrieved_at = ?, run_id = ?"
                " WHERE series_scope = ? AND subject = ? AND timeframe = ? AND bucket_ts = ?",
                (candle.open, candle.high, candle.low, candle.close, candle.volume_usd,
                 is_closed, retrieved_at, run_id, *key),
            )
            counters["candles_updated"] += 1


def _load_candles(
    conn: sqlite3.Connection,
    scope: str,
    subject: str,
    timeframe: str,
    *,
    start_ts: int,
    end_ts: int,
) -> list[ObservedCandle]:
    rows = conn.execute(
        "SELECT bucket_ts, open, high, low, close, volume_usd FROM candle"
        " WHERE series_scope = ? AND subject = ? AND timeframe = ?"
        " AND bucket_ts >= ? AND bucket_ts <= ? ORDER BY bucket_ts",
        (scope, subject, timeframe, start_ts, end_ts),
    ).fetchall()
    return [
        ObservedCandle(
            ts=int(row["bucket_ts"]),
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume_usd=row["volume_usd"],
        )
        for row in rows
    ]


def _merge_stored(fetched: Series, stored: list[ObservedCandle], *, now: int) -> list[ObservedCandle]:
    """Union of freshly fetched candles and stored ones, with closed rows winning.

    A closed bucket is authoritative: it was written once, from the response that saw it close.
    The open bucket is taken from this run's response when there is one.
    """
    merged: dict[int, ObservedCandle] = {c.ts: c for c in stored}
    for candle in fetched.candles:
        if candle.ts > now:
            continue
        existing = merged.get(candle.ts)
        if existing is not None and candle.ts + fetched.width <= now:
            continue
        merged[candle.ts] = ObservedCandle(
            ts=candle.ts,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume_usd=candle.volume_usd,
        )
    return [merged[ts] for ts in sorted(merged)]


def _upsert_metric(
    conn: sqlite3.Connection,
    mint: str,
    metric: str,
    horizon: str,
    result: MetricResult,
    *,
    series_scope: str | None,
    retrieved_at: int | None,
    now: int,
    run_id: str | None,
) -> bool:
    """Write one metric row and its components. Returns True when the row was written.

    A ``COMPUTED`` value is never replaced by ``UNAVAILABLE``: one failed request must not erase a
    number that came from data that has not changed since. Its components are left alone too.
    """
    conn.execute(
        "INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
        " computed_at, retrieved_at, run_id, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(mint, metric, horizon) DO UPDATE SET"
        "   status = excluded.status, value = excluded.value,"
        "   series_scope = excluded.series_scope, bucket_ts = excluded.bucket_ts,"
        "   computed_at = excluded.computed_at, retrieved_at = excluded.retrieved_at,"
        "   run_id = excluded.run_id, note = excluded.note"
        " WHERE NOT (metric.status = 'COMPUTED' AND excluded.status = 'UNAVAILABLE')",
        (
            mint,
            metric,
            horizon,
            result.status,
            result.value,
            series_scope,
            result.bucket_ts,
            now,
            retrieved_at,
            run_id,
            result.note,
        ),
    )
    row = conn.execute(
        "SELECT status FROM metric WHERE mint = ? AND metric = ? AND horizon = ?",
        (mint, metric, horizon),
    ).fetchone()
    if row is not None and row["status"] != result.status:
        return False

    conn.execute(
        "DELETE FROM metric_component WHERE mint = ? AND metric = ? AND horizon = ?",
        (mint, metric, horizon),
    )
    for component in result.components:
        conn.execute(
            "INSERT INTO metric_component (mint, metric, horizon, name, value, bucket_ts)"
            " VALUES (?,?,?,?,?,?)",
            (mint, metric, horizon, component.name, component.value, component.bucket_ts),
        )
    return True


# --------------------------------------------------------------------------- #
# one token
# --------------------------------------------------------------------------- #
@dataclass
class _Metrics:
    """One token's metric results, keyed by ``(metric, horizon)``."""

    results: dict[tuple[str, str], MetricResult] = field(default_factory=dict)
    scopes: dict[tuple[str, str], str | None] = field(default_factory=dict)
    retrieved: dict[tuple[str, str], int | None] = field(default_factory=dict)
    mismatch: bool = False
    mismatch_delta: float = 0.0
    mismatch_bucket: int | None = None
    compared: int = 0
    token_buckets: int = 0
    use_pool: bool = False


def _compute(
    *,
    launch_ts: int,
    now: int,
    token_hour: list[ObservedCandle],
    pool_hour: list[ObservedCandle],
    pool_day: list[ObservedCandle],
    token_hour_ok: bool,
    pool_hour_ok: bool,
    pool_day_ok: bool,
    retrieved_token_hour: int | None,
    retrieved_pool_hour: int | None,
    retrieved_day: int | None,
) -> _Metrics:
    """Run the §7 contracts over the merged series for one token."""
    out = _Metrics()
    exceeded, delta, bucket, compared, token_buckets = series_mismatch(
        token_hour, pool_hour, launch_ts=launch_ts, now=now
    )
    out.mismatch, out.mismatch_delta, out.mismatch_bucket = exceeded, delta, bucket
    out.compared, out.token_buckets = compared, token_buckets
    # §7.6 with the P10 coverage rule: the pool becomes the price source only when it covers
    # enough of the token series. The flag and the confidence drop are unchanged either way.
    out.use_pool = pool_price_source(
        exceeded=exceeded, compared=compared, token_buckets=token_buckets
    )

    if out.use_pool:
        primary = (pool_hour, pool_hour_ok, retrieved_pool_hour)
        primary_scope = "pool"
        fallback = (token_hour, token_hour_ok, retrieved_token_hour)
        fallback_scope = "token"
    else:
        primary = (token_hour, token_hour_ok, retrieved_token_hour)
        primary_scope = "token"
        fallback = (pool_hour, pool_hour_ok, retrieved_pool_hour)
        fallback_scope = "pool"

    def price_metric(
        function: Callable[..., MetricResult], **kwargs: object
    ) -> tuple[MetricResult, str, int | None]:
        """One price metric from the chosen series, falling back only when it has no value.

        P10: the coverage rule keeps a token on the token series whose 1h bucket can be missing
        while the pool has it. A metric the chosen series cannot compute is retried on the other
        series, so no value that exists today becomes a ``GAP``.

        Only a ``GAP`` falls back. A failed request (``UNAVAILABLE``) must not be hidden by the
        other series: the metric has no value because its data is missing, not because the
        other series disagreed.
        """
        result = function(
            primary[0], launch_ts=launch_ts, now=now, available=primary[1], **kwargs
        )
        if result.status != GAP:
            return result, primary_scope, primary[2]
        alternative = function(
            fallback[0], launch_ts=launch_ts, now=now, available=fallback[1], **kwargs
        )
        if alternative.status == COMPUTED:
            return alternative, fallback_scope, fallback[2]
        return result, primary_scope, primary[2]

    for label, seconds in PRICE_HORIZONS:
        result, metric_scope, retrieved = price_metric(price_change, horizon=seconds)
        out.results[("price_change", label)] = result
        out.scopes[("price_change", label)] = metric_scope
        out.retrieved[("price_change", label)] = retrieved

    # P1 candle-derived analytics read the same series and add no request. They follow the same
    # token/pool scope rule, so a mismatch never mixes two price sources in one token's page.
    for name, function in (
        ("intraday_range", intraday_range),
        ("volatility", volatility),
        ("max_drawdown", max_drawdown),
        ("time_to_peak", time_to_peak),
    ):
        result, metric_scope, retrieved = price_metric(function)
        out.results[(name, "")] = result
        out.scopes[(name, "")] = metric_scope
        out.retrieved[(name, "")] = retrieved

    out.results[("volume_decay", "")] = volume_decay(
        pool_day, launch_ts=launch_ts, now=now, available=pool_day_ok
    )
    out.scopes[("volume_decay", "")] = "pool"
    out.retrieved[("volume_decay", "")] = retrieved_day

    out.results[("inactivity_24h", "")] = inactivity_24h(
        pool_hour, launch_ts=launch_ts, now=now, available=pool_hour_ok
    )
    out.scopes[("inactivity_24h", "")] = "pool"
    out.retrieved[("inactivity_24h", "")] = retrieved_pool_hour
    return out


def _observe_token(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    row: sqlite3.Row | dict,
    *,
    options: ObserveOptions,
    now: int,
    run_id: str,
    counters: dict,
) -> TokenResult:
    mint = row["mint"]
    launch_ts = int(row["launch_ts"])
    pool = row["canonical_pool"]
    hour_end = min(launch_ts + HOURLY_WINDOW_DAYS * DAY, now)
    day_end = min(launch_ts + DAILY_WINDOW_DAYS * DAY, now)
    hour_start = launch_ts - (launch_ts % HOUR)
    day_start = launch_ts - (launch_ts % DAY)

    token_hour = _acquire_before(
        "token", mint, "hour", api.token_ohlcv, now=now, mint=mint,
        before_timestamp=hour_end, start_ts=hour_start,
        max_pages=options.max_backward_pages,
    )
    pool_hour = _acquire_before(
        "pool", pool, "hour", api.pool_ohlcv, now=now, address=pool,
        token=mint, before_timestamp=hour_end, start_ts=hour_start,
        max_pages=options.max_backward_pages,
    )
    pool_day = _acquire_before(
        "pool", pool, "day", api.pool_ohlcv, now=now, address=pool,
        token=mint, before_timestamp=day_end, start_ts=day_start,
        max_pages=options.max_backward_pages,
    )
    series = (token_hour, pool_hour, pool_day)
    counters["series_requested"] += len(series)
    counters["series_ok"] += sum(1 for s in series if s.ok)
    counters["series_failed"] += sum(1 for s in series if not s.ok)
    for failed in (s for s in series if not s.ok):
        # Bounded: the report keeps the first few reasons, the counters keep the totals.
        if len(counters["series_errors"]) < 20:
            counters["series_errors"].append(
                {"mint": mint, "series": f"{failed.scope}:{failed.timeframe}",
                 "error": failed.error}
            )

    t_result = TokenResult(mint=mint, status="observed")
    try:
        with _tx(conn):
            if not options.dry_run:
                _store_candles(conn, token_hour, now=now, run_id=run_id,
                               start_ts=hour_start, counters=counters)
                _store_candles(conn, pool_hour, now=now, run_id=run_id,
                               start_ts=hour_start, counters=counters)
                _store_candles(conn, pool_day, now=now, run_id=run_id,
                               start_ts=day_start, counters=counters)

            # Compute from what is *stored* plus this response, so a rerun (or a cache hit that
            # returns identical bodies) always computes over the same series.
            token_hours = _merge_stored(
                token_hour,
                _load_candles(conn, "token", mint, "hour", start_ts=hour_start, end_ts=hour_end),
                now=now,
            )
            pool_hours = _merge_stored(
                pool_hour,
                _load_candles(conn, "pool", pool, "hour", start_ts=hour_start, end_ts=hour_end),
                now=now,
            )
            pool_days = _merge_stored(
                pool_day,
                _load_candles(conn, "pool", pool, "day", start_ts=day_start, end_ts=day_end),
                now=now,
            )

            computed = _compute(
                launch_ts=launch_ts,
                now=now,
                token_hour=token_hours,
                pool_hour=pool_hours,
                pool_day=pool_days,
                token_hour_ok=token_hour.ok,
                pool_hour_ok=pool_hour.ok,
                pool_day_ok=pool_day.ok,
                retrieved_token_hour=token_hour.retrieved_at,
                retrieved_pool_hour=pool_hour.retrieved_at,
                retrieved_day=pool_day.retrieved_at,
            )

            if computed.mismatch:
                counters["mismatch_tokens"] += 1
            if not options.dry_run:
                for (metric, horizon), result in computed.results.items():
                    written = _upsert_metric(
                        conn,
                        mint,
                        metric,
                        horizon,
                        result,
                        series_scope=computed.scopes[(metric, horizon)],
                        retrieved_at=computed.retrieved[(metric, horizon)],
                        now=now,
                        run_id=run_id,
                    )
                    counters["metrics_written"] += int(written)
                    key = f"{metric}:{horizon}" if horizon else metric
                    counters["statuses"].setdefault(key, {})
                    counters["statuses"][key][result.status] = (
                        counters["statuses"][key].get(result.status, 0) + 1
                    )
                    t_result.metrics[key] = result.status
                    if result.computed:
                        counters["metrics_computed"] += 1

                if entry_bucket_partial(launch_ts):
                    _set_flag(
                        conn,
                        mint,
                        "entry_partial_bucket",
                        f"launch at {_iso(launch_ts)} starts inside the"
                        f" {_iso(hour_start)} hourly bucket",
                        now,
                    )

                if computed.mismatch:
                    # P10: say which source was used and why, so the flag is auditable. A pool
                    # that stopped trading after launch covers a couple of buckets; it stays
                    # flagged, but it does not become the price source on that evidence.
                    if computed.use_pool:
                        source = (
                            f"compared over {computed.compared} hourly buckets, so price"
                            f" metrics use pool prices"
                        )
                    else:
                        source = (
                            f"the pool series covers only {computed.compared} of"
                            f" {computed.token_buckets} hourly buckets, so price metrics stay on"
                            f" the token series unless it cannot compute"
                        )
                    _set_flag(
                        conn,
                        mint,
                        "series_mismatch",
                        f"token and canonical-pool hourly closes differ by up to"
                        f" {computed.mismatch_delta:.2%}"
                        f" at {_iso(computed.mismatch_bucket)}; {source}",
                        now,
                    )
                    confidence = row["identity_confidence"]
                    if confidence in _CONFIDENCE_NEXT:
                        conn.execute(
                            "UPDATE token SET identity_confidence = ?, updated_at = ?"
                            " WHERE mint = ?",
                            (_CONFIDENCE_NEXT[confidence], now, mint),
                        )
                        counters["confidence_reduced"] += 1

                conn.execute(
                    "UPDATE token SET"
                    " state = CASE WHEN state = 'RESOLVED' THEN 'OBSERVING' ELSE state END,"
                    " observation_count = observation_count + 1,"
                    " first_observed_at = COALESCE(first_observed_at, ?),"
                    " last_observed_at = ?, updated_at = ?"
                    " WHERE mint = ?",
                    (now, now, now, mint),
                )
    except sqlite3.Error as exc:
        t_result.status = "failed"
        t_result.detail = f"write_failed: {exc}"
        counters["tokens_failed"] += 1
        return t_result

    if options.dry_run:
        t_result.status = "dry_run"
        counters["tokens_observed"] += 1
    elif token_hour.ok and pool_hour.ok and pool_day.ok:
        counters["tokens_observed"] += 1
    else:
        t_result.status = "observed_partial"
        t_result.detail = "; ".join(s.error or "" for s in series if not s.ok) or None
        counters["tokens_partial"] += 1
    return t_result


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def run_observation(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    options: ObserveOptions | None = None,
    *,
    now: int | None = None,
    run_id: str | None = None,
) -> ObserveResult:
    """Observe every due selected token. One transaction per mint; failures stay local."""
    options = options or ObserveOptions()
    started = int(now if now is not None else time.time())
    run_id = claim_run_id(conn, run_id or make_run_id(started, options))
    if getattr(api.client, "run_id", run_id) != run_id:
        api.client.set_run_id(run_id)

    counters: dict = {
        "tokens_considered": 0,
        "tokens_observed": 0,
        "tokens_partial": 0,
        "tokens_failed": 0,
        "tokens_not_observed": 0,
        "tokens_not_eligible": 0,
        "series_requested": 0,
        "series_ok": 0,
        "series_failed": 0,
        "series_errors": [],
        "candles_inserted": 0,
        "candles_updated": 0,
        "candles_immutable": 0,
        "metrics_written": 0,
        "metrics_computed": 0,
        "statuses": {},
        "mismatch_tokens": 0,
        "confidence_reduced": 0,
        "api_calls": 0,
        "cache_hits": 0,
        "budget_exhausted": False,
        "dry_run": options.dry_run,
    }
    result = ObserveResult(
        run_id=run_id,
        outcome="failed",
        started_at=started,
        finished_at=started,
        dry_run=options.dry_run,
        counters=counters,
    )

    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome, counters)"
        " VALUES (?, 'observe', ?, 'running', '{}')"
        " ON CONFLICT(run_id) DO UPDATE SET started_at = excluded.started_at,"
        " finished_at = NULL, outcome = 'running', counters = '{}', error = NULL",
        (run_id, started),
    )

    mints = select_work(conn, options, now=started)
    counters["tokens_considered"] = len(mints)
    fatal: str | None = None
    stop = False

    for mint in mints:
        if stop:
            break
        row = conn.execute(
            "SELECT mint, launch_ts, canonical_pool, state, identity_confidence, last_observed_at"
            " FROM token WHERE mint = ?",
            (mint,),
        ).fetchone()
        if row is None:
            result.tokens.append(
                TokenResult(mint=mint, status="not_observed", detail="mint is not in the database")
            )
            counters["tokens_not_observed"] += 1
            continue
        if row["state"] not in ("RESOLVED", "OBSERVING") or row["canonical_pool"] is None:
            result.tokens.append(
                TokenResult(
                    mint=mint,
                    status="not_eligible",
                    detail=(
                        f"state={row['state']}"
                        + ("" if row["canonical_pool"] else ", no canonical pool")
                    ),
                )
            )
            counters["tokens_not_eligible"] += 1
            continue
        try:
            outcome = _observe_token(
                conn, api, row, options=options, now=started, run_id=run_id, counters=counters
            )
        except BudgetExhausted as exc:
            counters["budget_exhausted"] = True
            fatal = f"budget exhausted: {exc}"
            stop = True
            break
        except AuthError as exc:
            fatal = f"authentication failed: {exc}"
            stop = True
            break
        result.tokens.append(outcome)
        _log("token_observed", mint=mint, status=outcome.status)

    finished = int(now if now is not None else time.time())
    result.finished_at = max(finished, started)
    counters["api_calls"], counters["cache_hits"] = ledger_counts(conn, run_id)

    observed = counters["tokens_observed"] + counters["tokens_partial"]
    if fatal is not None and observed == 0:
        outcome_name = "failed"
    elif (
        counters["tokens_failed"]
        or counters["tokens_partial"]
        or counters["series_failed"]
        or counters["budget_exhausted"]
        or counters["tokens_not_observed"]
    ):
        outcome_name = "partial" if observed else "failed"
    else:
        outcome_name = "ok"
    result.outcome = outcome_name
    result.error = fatal

    conn.execute(
        "UPDATE ingest_run SET finished_at = ?, outcome = ?, counters = ?, error = ?"
        " WHERE run_id = ?",
        (result.finished_at, outcome_name, json.dumps(counters, sort_keys=True), fatal, run_id),
    )
    _log(
        "run_finished",
        run_id=run_id,
        outcome=outcome_name,
        observed=observed,
        failed=counters["tokens_failed"],
        dry_run=options.dry_run,
    )
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.observe",
        description="Rigzy M5 — acquire candles and compute launch-relative metrics.",
        epilog=(
            "exit codes: 0 every token observed and every series fetched, 3 partial (a token or "
            "series failed, or the budget stopped the run), 1 failed (nothing observed)"
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument(
        "--mint",
        action="append",
        default=None,
        metavar="MINT",
        help="observe only this mint (repeatable); default is every due eligible token",
    )
    parser.add_argument(
        "--limit", type=int, default=0, metavar="N", help="observe at most N tokens (0 = no bound)"
    )
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help=f"oldest launch to observe (default: {DEFAULT_MAX_AGE_DAYS})",
    )
    parser.add_argument(
        "--refresh-seconds",
        type=int,
        default=DEFAULT_REFRESH_SECONDS,
        help=f"do not re-observe a token seen this recently (default: {DEFAULT_REFRESH_SECONDS})",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="fetch and compute without writing candles or metrics"
    )
    parser.add_argument("--report", default=None, help="write a sanitized JSON run report here")
    parser.add_argument("--run-id", default=None, help="override the deterministic run id")
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )

    try:
        options = ObserveOptions(
            mints=tuple(args.mint) if args.mint else None,
            limit=args.limit,
            dry_run=args.dry_run,
            max_age_days=args.max_age_days,
            refresh_seconds=args.refresh_seconds,
        )
    except (ValueError, InvalidIdentifier) as exc:
        print(f"observe: {exc}", file=sys.stderr)
        return EXIT_FAILED

    started = int(time.time())
    run_id = args.run_id or make_run_id(started, options)
    path = Path(args.db) if args.db else db_path()

    conn = None
    client = None
    try:
        conn = init_db(path)
        client = CoinGeckoClient(ClientConfig.from_env(scheduled=True), conn, run_id=run_id)
        result = run_observation(
            conn, CoinGeckoOnchain(client), options, now=started, run_id=run_id
        )
    except (MissingApiKey, SourceError) as exc:
        print(f"observe: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except sqlite3.Error as exc:
        print(f"observe: database error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        if client is not None:
            client.close()
        if conn is not None:
            conn.close()

    print(result.summary)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(result.to_report(), indent=2) + "\n", encoding="utf-8"
        )
        print(f"report written to {report_path}")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
