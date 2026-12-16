/**
 * Typed client for the Rigzy read API.
 *
 * Every response object mirrors `backend/api/schemas.py`. A metric keeps `status` next to
 * `value`, and `value` is `null` whenever the status is not `COMPUTED` — the type makes it
 * impossible to render a missing measurement as zero by accident.
 */

export type MetricStatus =
  | "COMPUTED"
  | "NOT_YET_ELAPSED"
  | "INSUFFICIENT_WINDOW"
  | "GAP"
  | "UNAVAILABLE"
  | "UNDEFINED_BASIS"
  | "NOT_COMPUTABLE_NO_DAY1_VOLUME";

export type BenchmarkStatus = "COMPUTED" | "INSUFFICIENT_SAMPLE" | "ACCUMULATING";

export type CohortLevel = "EXACT" | "DROP_DEX" | "DROP_QUOTE" | "WEEK" | "MONTH";

export interface Flag {
  flag: string;
  detail: string | null;
  first_seen_at: string | null;
  last_seen_at: string | null;
}

export interface TokenIdentity {
  mint: string;
  symbol: string | null;
  name: string | null;
  launch_ts: number;
  launch_at: string;
  launch_day: string;
  age_seconds: number;
  age_bucket: string;
  state: string;
  identity_confidence: string | null;
  observation_count: number;
  last_observed_at: string | null;
  flags: Flag[];
}

export interface CanonicalPool {
  address: string;
  dex: string;
  quote_class: string;
  quote_symbol: string | null;
  created_ts: number;
  created_at: string;
  reserve_usd_current: number | null;
  reserve_usd_at: string | null;
  reserve_note: string;
}

export interface PoolBreakdown {
  canonical: number;
  sibling: number;
  expansion: number;
  excluded: number;
  unknown: number;
  total: number;
}

export interface HistoryReason {
  code: string;
  detail: string;
}

export interface HistoryCompleteness {
  complete: boolean;
  reasons: HistoryReason[];
  computed_horizons: string[];
  missing_horizons: string[];
}

export interface RunInfo {
  run_id: string;
  outcome: string;
  finished_at: string | null;
  age_seconds: number | null;
}

export interface Freshness {
  last_observed_at: string | null;
  last_observe: RunInfo | null;
}

export interface FlowWindow {
  window: string;
  observed_ts: number;
  observed_at: string;
  buys: number | null;
  sells: number | null;
  buyers: number | null;
  sellers: number | null;
  unique_traders: number | null;
  buy_share: number | null;
  volume_usd: number | null;
  fdv_usd: number | null;
  market_cap_usd: number | null;
  base_price_usd: number | null;
  source: string;
  retrieved_at: string | null;
}

export interface FlowReserve {
  observations: number;
  first_observed_at: string | null;
  last_observed_at: string | null;
  first_reserve_usd: number | null;
  last_reserve_usd: number | null;
  change_usd: number | null;
  change_ratio: number | null;
  coverage_note: string;
}

export interface FlowBlock {
  pool_address: string;
  available: boolean;
  observed_at: string | null;
  observations: number;
  first_observed_at: string | null;
  last_observed_at: string | null;
  windows: Record<string, FlowWindow>;
  reserve: FlowReserve | null;
  note: string;
}

export interface CrossPoolShare {
  address: string;
  dex: string | null;
  relation: string | null;
  is_canonical: boolean;
  volume_usd: number | null;
  volume_share: number | null;
  buys: number | null;
  sells: number | null;
  buy_share: number | null;
}

export interface CrossPoolCanonical {
  address: string;
  dex: string | null;
  volume_usd: number | null;
  buys: number | null;
  sells: number | null;
  buy_share: number | null;
  share_of_total: number | null;
}

export interface CrossPoolPeriod {
  period_start: string;
  observed_ts: number;
  observed_at: string;
  volume_usd: number | null;
  buys: number | null;
  sells: number | null;
  pools_observed: number;
  volume_change_usd: number | null;
  volume_change_ratio: number | null;
}

export interface CrossPoolWindow {
  window: string;
  observed_ts: number;
  observed_at: string;
  period_start: string;
  period_seconds: number;
  volume_usd: number | null;
  buys: number | null;
  sells: number | null;
  buy_share: number | null;
  pools_observed: number;
  pools_total: number;
  complete: boolean;
  partial: boolean;
  pools_missing_volume: number;
  largest_pool_address: string | null;
  largest_pool_share: number | null;
  canonical: CrossPoolCanonical | null;
  pools: CrossPoolShare[];
  pools_truncated: boolean;
  history: CrossPoolPeriod[];
  coverage_note: string;
}

export interface CrossPoolBlock {
  available: boolean;
  canonical_pool: string | null;
  pools_total: number;
  pools_with_observations: number;
  observed_at: string | null;
  period_seconds: number;
  windows: Record<string, CrossPoolWindow>;
  note: string;
}

export interface OutcomeBenchmark {
  key: string;
  metric: string;
  horizon: string;
  label: string;
  unit: string;
  window_seconds: number;
  stage: string;
  status: "COMPUTED" | "INSUFFICIENT_SAMPLE" | "ACCUMULATING" | "UNAVAILABLE";
  subject_status: string;
  value: number | null;
  percentile: number | null;
  level: string | null;
  cell_key: string | null;
  window_start: string | null;
  window_end: string | null;
  n_peers: number;
  n_computed: number;
  peers_required: number;
  peer_coverage: number | null;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p90: number | null;
  min_value: number | null;
  max_value: number | null;
  excluded_by_status: Record<string, number>;
  coverage_note: string;
}

export interface OutcomesBlock {
  available: boolean;
  benchmarks: OutcomeBenchmark[];
  note: string;
}

export interface TokenDetail {
  token: TokenIdentity;
  canonical_pool: CanonicalPool | null;
  pools: PoolBreakdown;
  history: HistoryCompleteness;
  freshness: Freshness;
  flow: FlowBlock | null;
  cross_pool: CrossPoolBlock | null;
  outcomes: OutcomesBlock | null;
}

export type Metric =
  | {
      status: "COMPUTED";
      status_text: string;
      value: number;
      unit: string;
      display: string;
      series_scope: string | null;
      bucket_ts: number | null;
      bucket_at: string | null;
      retrieved_at: string | null;
      computed_at: string | null;
      note: string | null;
    }
  | {
      status: Exclude<MetricStatus, "COMPUTED">;
      status_text: string;
      value: null;
      unit: null;
      display: null;
      series_scope: string | null;
      bucket_ts: number | null;
      bucket_at: string | null;
      retrieved_at: string | null;
      computed_at: string | null;
      note: string | null;
    };

export interface EntryPoint {
  value: number;
  bucket_ts: number | null;
  bucket_at: string | null;
}

export interface CandleMetricBlock {
  metric: Metric;
  observed_buckets: number | null;
  expected_buckets: number | null;
}

export interface IntradayRangeBlock extends CandleMetricBlock {
  entry: number | null;
  high: number | null;
  low: number | null;
}

export interface VolatilityBlock extends CandleMetricBlock {
  returns: number | null;
  mean_return: number | null;
}

export interface DrawdownBlock extends CandleMetricBlock {
  peak: number | null;
  trough: number | null;
  peak_at: string | null;
  trough_at: string | null;
}

export interface TimeToPeakBlock extends CandleMetricBlock {
  peak: number | null;
  peak_at: string | null;
}

export interface TokenMetrics {
  mint: string;
  price_change: {
    entry: EntryPoint | null;
    horizons: Record<string, Metric>;
  };
  volume_decay: {
    metric: Metric;
    components: Record<string, number | null>;
  };
  inactivity_24h: {
    metric: Metric;
    observed_buckets: number | null;
    expected_buckets: number | null;
    zero_buckets: number | null;
  };
  intraday_range: IntradayRangeBlock;
  volatility: VolatilityBlock;
  max_drawdown: DrawdownBlock;
  time_to_peak: TimeToPeakBlock;
  freshness: Freshness;
  computed_at: string | null;
}

export interface Quartiles {
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p90: number | null;
  min: number | null;
  max: number | null;
}

export interface Benchmark {
  status: BenchmarkStatus;
  percentile: number | null;
  percentile_display: string | null;
  n_peers: number;
  n_computed: number;
  peers_required: number;
  level: CohortLevel;
  cell_key: string;
  window_start: string | null;
  window_end: string | null;
  subject_value: number | null;
  subject_display: string | null;
  quartiles: Quartiles | null;
  excluded_by_status: Record<string, number>;
  age_bucket: string;
  snapshot_at: string;
  computed_at: string | null;
}

export interface BenchmarkSlot {
  horizon: string;
  metric_status: string;
  snapshot: Benchmark | null;
  reason: string | null;
}

export interface Benchmarks {
  mint: string;
  snapshot_at: string | null;
  horizons: BenchmarkSlot[];
  rules: Record<string, string>;
}

export interface Health {
  ok: boolean;
  version: string;
  db: { ok: boolean; tokens: number; metrics: number; snapshots: number; size_mb: number };
  jobs: Record<string, RunInfo>;
  stale: boolean;
  reasons: string[];
  generated_at: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly mint: string | null;

  constructor(status: number, code: string, message: string, mint: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.mint = mint;
  }
}

export const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

async function getJson<T>(path: string, fresh = false): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      headers: { accept: "application/json" },
      ...(fresh ? { cache: "no-store" as const } : { next: { revalidate: 60 } }),
    });
  } catch {
    throw new ApiError(503, "API_UNREACHABLE", "The Rigzy API could not be reached.");
  }

  if (!response.ok) {
    let code = "API_ERROR";
    let message = `The API answered ${response.status}.`;
    let mint: string | null = null;
    try {
      const body = (await response.json()) as {
        error?: { code?: string; message?: string; mint?: string };
      };
      code = body.error?.code ?? code;
      message = body.error?.message ?? message;
      mint = body.error?.mint ?? null;
    } catch {
      // A non-JSON error body keeps the generic message.
    }
    throw new ApiError(response.status, code, message, mint);
  }

  return (await response.json()) as T;
}

export function getToken(mint: string, fresh = false): Promise<TokenDetail> {
  return getJson<TokenDetail>(`/api/tokens/${mint}`, fresh);
}

export function getTokenMetrics(mint: string, fresh = false): Promise<TokenMetrics> {
  return getJson<TokenMetrics>(`/api/tokens/${mint}/metrics`, fresh);
}

export function getTokenBenchmarks(mint: string, fresh = false): Promise<Benchmarks> {
  return getJson<Benchmarks>(`/api/tokens/${mint}/benchmarks`, fresh);
}

export interface ResolveResult {
  mint: string;
  status: string;
  observed: boolean;
  message: string;
  provider_requests: number;
  canonical_pool: string | null;
  pools_found: number;
  candles_hourly: number;
  candles_daily: number;
  metrics_computed: number;
  metrics_unavailable: number;
  cohorts_computed: number;
  insufficient_history_detail: string | null;
  completed_at: string | null;
}

export function getHealth(): Promise<Health> {
  return getJson<Health>("/health");
}

/** Run on-demand discovery for a mint Rigzy has not observed yet. Never cached. */
export async function resolveToken(mint: string): Promise<ResolveResult> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/tokens/${mint}/resolve`, {
      method: "POST",
      headers: { accept: "application/json" },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(503, "API_UNREACHABLE", "The Rigzy API could not be reached.");
  }
  if (!response.ok) {
    let code = "API_ERROR";
    let message = `The API answered ${response.status}.`;
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string } };
      code = body.error?.code ?? code;
      message = body.error?.message ?? message;
    } catch {
      // Keep the generic message for a non-JSON error body.
    }
    throw new ApiError(response.status, code, message, mint);
  }
  return (await response.json()) as ResolveResult;
}
