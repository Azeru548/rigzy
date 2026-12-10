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


class TokenDetailResponse(BaseModel):
    token: TokenIdentity
    canonical_pool: CanonicalPool | None = None
    pools: PoolBreakdown
    history: HistoryCompleteness
    freshness: Freshness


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


class MetricsResponse(BaseModel):
    mint: str
    price_change: PriceChangeBlock
    volume_decay: VolumeDecayBlock
    inactivity_24h: InactivityBlock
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
    status: str  # fresh | stale | failing | missing
    last_completed: RunInfo | None = None  # newest ok or partial run: the staleness clock
    last_run: RunInfo | None = None
    age_seconds: int | None = None
    reason: str | None = None


class IngestionHealth(BaseModel):
    ok: bool
    status: str  # healthy | stale | failing
    reasons: list[str] = Field(default_factory=list)
    jobs: dict[str, JobHealth] = Field(default_factory=dict)
    failed_runs_24h: int = 0
    partial_runs_24h: int = 0
    generated_at: str
