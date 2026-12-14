"""Typed response models for the read API (M7).

The shape mirrors architecture §3, with two deliberate differences:

* numbers are returned exactly as stored (ratios), and ``display`` is the only formatted value;
* a non-computed metric carries ``value: null`` and its status, so a missing number can never be
  rendered as ``0`` by a client that trusts the payload.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

VERSION = "0.1.0"

#: Human text for every status the metric engine can return (spec §7.1).
STATUS_TEXT: dict[str, str] = {
    "COMPUTED": "measured",
    "NOT_YET_ELAPSED": "not yet available",
    "INSUFFICIENT_WINDOW": "too new to measure",
    "GAP": "data gap",
    "UNAVAILABLE": "API coverage missing",
    "UNDEFINED_BASIS": "price basis unavailable",
    "NOT_COMPUTABLE_NO_DAY1_VOLUME": "no day-1 volume",
}


class ErrorBody(BaseModel):
    code: str
    message: str
    mint: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class Flag(BaseModel):
    flag: str
    detail: str | None = None
    first_seen_at: str | None = None
    last_seen_at: str | None = None


class TokenIdentity(BaseModel):
    mint: str
    symbol: str | None = None
    name: str | None = None
    launch_ts: int
    launch_at: str
    launch_day: str
    age_seconds: int
    age_bucket: str
    state: str
    identity_confidence: str | None = None
    observation_count: int
    last_observed_at: str | None = None
    flags: list[Flag] = Field(default_factory=list)


class CanonicalPool(BaseModel):
    address: str
    dex: str
    quote_class: str
    quote_symbol: str | None = None
    created_ts: int
    created_at: str
    reserve_usd_current: float | None = None
    reserve_usd_at: str | None = None
    reserve_note: str = "current snapshot, not at launch"


class PoolBreakdown(BaseModel):
    canonical: int = 0
    sibling: int = 0
    expansion: int = 0
    excluded: int = 0
    unknown: int = 0
    total: int = 0


class HistoryReason(BaseModel):
    code: str
    detail: str


class HistoryCompleteness(BaseModel):
    complete: bool
    reasons: list[HistoryReason] = Field(default_factory=list)
    computed_horizons: list[str] = Field(default_factory=list)
    missing_horizons: list[str] = Field(default_factory=list)


class RunInfo(BaseModel):
    run_id: str
    outcome: str
    finished_at: str | None = None
    age_seconds: int | None = None


class Freshness(BaseModel):
    last_observed_at: str | None = None
    last_observe: RunInfo | None = None


class FlowWindow(BaseModel):
    """One rolling window as the source reported it at ``observed_at``.

    ``buys``/``sells`` are counts inside the window, never a launch-window statistic, and
    ``buy_share`` is undefined (``None``) when both counts are absent or both are zero.
    """

    window: str
    observed_ts: int
    observed_at: str
    buys: int | None = None
    sells: int | None = None
    buyers: int | None = None
    sellers: int | None = None
    unique_traders: int | None = None
    buy_share: float | None = None
    volume_usd: float | None = None
    fdv_usd: float | None = None
    market_cap_usd: float | None = None
    base_price_usd: float | None = None
    source: str
    retrieved_at: str | None = None


class FlowReserve(BaseModel):
    """Reserve change between the first and latest stored observation of one pool.

    It describes only the period Rigzy has watched: no value before collection began exists, and
    ``observations < 2`` means no change can be formed yet.
    """

    observations: int
    first_observed_at: str | None = None
    last_observed_at: str | None = None
    first_reserve_usd: float | None = None
    last_reserve_usd: float | None = None
    change_usd: float | None = None
    change_ratio: float | None = None
    coverage_note: str = "change since the first stored observation; no earlier value exists"


class FlowBlock(BaseModel):
    """Forward-only trading flow. Absent windows are absent because no body reported them."""

    pool_address: str
    available: bool
    observed_at: str | None = None
    observations: int = 0
    first_observed_at: str | None = None
    last_observed_at: str | None = None
    windows: dict[str, FlowWindow] = Field(default_factory=dict)
    reserve: FlowReserve | None = None
    note: str = "rolling windows as reported by the feed; not individual trades"


class CrossPoolShare(BaseModel):
    """One pool's contribution to a cross-pool window in one observation period."""

    address: str
    dex: str | None = None
    relation: str | None = None
    is_canonical: bool = False
    volume_usd: float | None = None
    volume_share: float | None = None
    buys: int | None = None
    sells: int | None = None
    buy_share: float | None = None


class CrossPoolCanonical(BaseModel):
    """The launch pool alone, never added to a cross-pool total."""

    address: str
    dex: str | None = None
    volume_usd: float | None = None
    buys: int | None = None
    sells: int | None = None
    buy_share: float | None = None
    share_of_total: float | None = None


class CrossPoolPeriod(BaseModel):
    """One observation period of a window, for change over time."""

    period_start: str
    observed_ts: int
    observed_at: str
    volume_usd: float | None = None
    buys: int | None = None
    sells: int | None = None
    pools_observed: int = 0
    volume_change_usd: float | None = None
    volume_change_ratio: float | None = None


class CrossPoolWindow(BaseModel):
    """One rolling window summed across pools at one compatible observation period.

    ``volume_usd`` is ``None`` when an observed pool had no value, so a partial sum is never
    shown as a total. ``complete`` is false when a known pool of the mint did not contribute.
    """

    window: str
    observed_ts: int
    observed_at: str
    period_start: str
    period_seconds: int
    volume_usd: float | None = None
    buys: int | None = None
    sells: int | None = None
    buy_share: float | None = None
    pools_observed: int = 0
    pools_total: int = 0
    complete: bool = False
    partial: bool = False
    pools_missing_volume: int = 0
    largest_pool_address: str | None = None
    largest_pool_share: float | None = None
    canonical: CrossPoolCanonical | None = None
    pools: list[CrossPoolShare] = Field(default_factory=list)
    pools_truncated: bool = False
    history: list[CrossPoolPeriod] = Field(default_factory=list)
    coverage_note: str = ""


class CrossPoolBlock(BaseModel):
    """Cross-pool activity of one mint, aggregated from stored forward observations."""

    available: bool
    canonical_pool: str | None = None
    pools_total: int = 0
    pools_with_observations: int = 0
    observed_at: str | None = None
    period_seconds: int
    windows: dict[str, CrossPoolWindow] = Field(default_factory=dict)
    note: str = ""


class OutcomeBenchmark(BaseModel):
    """One metric compared with historical launches at the same stage.

    ``status`` is ``COMPUTED`` only when a percentile exists. Otherwise it is
    ``INSUFFICIENT_SAMPLE``/``ACCUMULATING`` (the subject is measured, the peers are too few) or
    ``UNAVAILABLE`` (the subject itself has no measured value). ``excluded_by_status`` counts the
    comparable launches that could not enter the distribution, so a small sample is explainable.
    """

    key: str
    metric: str
    horizon: str
    label: str
    unit: str
    window_seconds: int
    stage: str
    status: str
    subject_status: str
    value: float | None = None
    percentile: float | None = None
    level: str | None = None
    cell_key: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    n_peers: int = 0
    n_computed: int = 0
    peers_required: int = 0
    peer_coverage: float | None = None
    p25: float | None = None
    p50: float | None = None
    p75: float | None = None
    p90: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    excluded_by_status: dict[str, int] = Field(default_factory=dict)
    coverage_note: str = ""


class OutcomesBlock(BaseModel):
    """Historical outcome benchmarks of one token. Descriptive, never predictive."""

    available: bool
    benchmarks: list[OutcomeBenchmark] = Field(default_factory=list)
    note: str = ""


class TokenDetailResponse(BaseModel):
    token: TokenIdentity
    canonical_pool: CanonicalPool | None = None
    pools: PoolBreakdown
    history: HistoryCompleteness
    freshness: Freshness
    flow: FlowBlock | None = None
    cross_pool: CrossPoolBlock | None = None
    outcomes: OutcomesBlock | None = None


class Metric(BaseModel):
    status: str
    status_text: str
    value: float | None = None
    unit: str | None = None
    display: str | None = None
    series_scope: str | None = None
    bucket_ts: int | None = None
    bucket_at: str | None = None
    retrieved_at: str | None = None
    computed_at: str | None = None
    note: str | None = None


class EntryPoint(BaseModel):
    value: float
    bucket_ts: int | None = None
    bucket_at: str | None = None


class PriceChangeBlock(BaseModel):
    entry: EntryPoint | None = None
    horizons: dict[str, Metric]


class VolumeDecayBlock(BaseModel):
    metric: Metric
    components: dict[str, float | None]


class InactivityBlock(BaseModel):
    metric: Metric
    observed_buckets: int | None = None
    expected_buckets: int | None = None
    zero_buckets: int | None = None


class CandleMetricBlock(BaseModel):
    """A candle-derived metric (P1) with the coverage behind it.

    ``observed_buckets`` and ``expected_buckets`` are always present, even when the status is not
    ``COMPUTED``: they are the evidence that separates "too young" from "bad data".
    """

    metric: Metric
    observed_buckets: int | None = None
    expected_buckets: int | None = None


class IntradayRangeBlock(CandleMetricBlock):
    entry: float | None = None
    high: float | None = None
    low: float | None = None


class VolatilityBlock(CandleMetricBlock):
    returns: int | None = None
    mean_return: float | None = None


class DrawdownBlock(CandleMetricBlock):
    peak: float | None = None
    trough: float | None = None
    peak_at: str | None = None
    trough_at: str | None = None


class TimeToPeakBlock(CandleMetricBlock):
    peak: float | None = None
    peak_at: str | None = None


class MetricsResponse(BaseModel):
    mint: str
    price_change: PriceChangeBlock
    volume_decay: VolumeDecayBlock
    inactivity_24h: InactivityBlock
    intraday_range: IntradayRangeBlock
    volatility: VolatilityBlock
    max_drawdown: DrawdownBlock
    time_to_peak: TimeToPeakBlock
    freshness: Freshness
    computed_at: str | None = None


class Quartiles(BaseModel):
    p25: float | None = None
    p50: float | None = None
    p75: float | None = None
    p90: float | None = None
    min: float | None = None
    max: float | None = None


class Benchmark(BaseModel):
    status: str
    percentile: float | None = None
    percentile_display: str | None = None
    n_peers: int
    n_computed: int
    peers_required: int
    level: str
    cell_key: str
    window_start: str | None = None
    window_end: str | None = None
    subject_value: float | None = None
    subject_display: str | None = None
    quartiles: Quartiles | None = None
    excluded_by_status: dict[str, int] = Field(default_factory=dict)
    age_bucket: str
    snapshot_at: str
    computed_at: str | None = None


class BenchmarkSlot(BaseModel):
    horizon: str
    metric_status: str
    snapshot: Benchmark | None = None
    reason: str | None = None


class BenchmarksResponse(BaseModel):
    mint: str
    snapshot_at: str | None = None
    horizons: list[BenchmarkSlot]
    rules: dict[str, str]


class DbHealth(BaseModel):
    ok: bool
    tokens: int = 0
    metrics: int = 0
    snapshots: int = 0
    size_mb: float = 0.0


class ResolveResponse(BaseModel):
    """Outcome of one on-demand lookup for a mint.

    ``status`` is one of ``resolved``, ``resolved_incomplete``, ``not_eligible``,
    ``no_pools``, ``api_failure``, ``budget_exhausted``, ``rate_limited``, ``auth_failed``.
    ``observed`` is true only when the mint is now present in the database, so a client can
    distinguish "analysis ready" from "nothing was collected" without guessing.
    """

    mint: str
    status: str
    observed: bool = False
    message: str = ""
    provider_requests: int = 0
    canonical_pool: str | None = None
    pools_found: int = 0
    candles_minute: int = 0
    candles_hourly: int = 0
    candles_daily: int = 0
    metrics_computed: int = 0
    metrics_unavailable: int = 0
    cohorts_computed: int = 0
    insufficient_history_detail: str | None = None
    completed_at: str | None = None


class HealthResponse(BaseModel):
    """Liveness only: the process answers and the database can be read.

    Ingestion freshness is deliberately *not* part of this payload: a readable database with a
    dead discovery job must not be described as healthy.
    """

    ok: bool
    status: str
    version: str
    db: DbHealth
    generated_at: str


class JobHealth(BaseModel):
    job: str
    interval_seconds: int
    #: ``fresh`` healthy and current; ``degraded`` the latest run was partial but wrote data and
    #: retries (recoverable); ``failing`` the latest run failed; ``stale`` past its interval;
    #: ``missing`` no run has produced data.
    status: str
    last_completed: RunInfo | None = None  # newest ok or partial run: the staleness clock
    last_run: RunInfo | None = None
    age_seconds: int | None = None
    reason: str | None = None


class IngestionHealth(BaseModel):
    ok: bool
    #: ``ok`` is true for ``healthy`` and ``degraded``: a degraded pipeline still serves current
    #: data and recovers by itself, so it is not a 503.
    status: str  # healthy | degraded | stale | failing
    reasons: list[str] = Field(default_factory=list)
    jobs: dict[str, JobHealth] = Field(default_factory=dict)
    failed_runs_24h: int = 0
    partial_runs_24h: int = 0
    generated_at: str
