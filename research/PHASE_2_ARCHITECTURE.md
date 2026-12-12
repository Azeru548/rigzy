# Phase 2 — Rigzy Architecture (MVP)

**Status:** authoritative for milestones M0–M8. Companion to `PHASE_2_MVP_SPEC.md` and
`research/PHASE_2_DATA_MODEL.md`.
**Constraint:** one developer, hackathon timeline, one analytics key that expires **2026-12-31**.
**Principle:** the smallest system that can honestly answer "what did this launch do, compared with similar
launches?" — no queue, no cache server, no microservices, no data warehouse.

---

## 1. Topology

```
┌──────────────────────── Vercel (Next.js App Router) ────────────────────────┐
│  /                  landing            /token/[mint]   analysis             │
│  /cohort            distribution       /launches       history              │
│  Server Components, fetch(..., { next: { revalidate: 60 } })                 │
└───────────────────────────────────┬─────────────────────────────────────────┘
                                    │ HTTPS, CORS allowlist, 10s timeout
┌───────────────────────────────────▼─────────────────────────────────────────┐
│  Fly.io machine  (shared-cpu-1x, 512 MB, 1 GB volume at /data)              │
│                                                                             │
│  ┌──────────────────┐   ┌──────────────────────────────────────────────┐    │
│  │ FastAPI (uvicorn)│   │ Scheduler (APScheduler, in-process)          │    │
│  │ read-only routes │   │ discover(30m) resolve(30m) observe(1h)       │    │
│  │ /v1/* /healthz   │   │ freeze_mature(1d) cohort_snapshot(1h)        │    │
│  └────────┬─────────┘   │ cleanup(1d)                                  │    │
│           │             └───────────────────┬──────────────────────────┘    │
│           │                                 │                               │
│           └──────────────┬──────────────────┘                               │
│                          ▼                                                  │
│              ┌───────────────────────┐        ┌────────────────────────┐    │
│              │ SQLite (WAL)          │        │ CoinGecko Onchain      │    │
│              │ /data/rigzy.db        │        │ pro-api, Analyst key   │    │
│              │ 1 writer, N readers   │        └────────────────────────┘    │
│              └───────────────────────┘                                      │
└─────────────────────────────────────────────────────────────────────────────┘
```

Why this and not something bigger:

* **One process, two roles.** The API and the jobs share the process because they share the database and the
  rate limiter. On a single 512 MB machine that is the only way `observe` cannot starve reads: the SQLite
  reader path is a separate connection in WAL mode, and jobs yield with `asyncio.sleep` between tokens.
* **SQLite, not Postgres.** One writer, ~120k candle writes/day, and a read path that is a handful of indexed
  lookups. Postgres buys concurrency the MVP does not have and costs a managed instance. The migration path is
  documented and mechanical (data model §11).
* **No Redis.** The HTTP cache is a SQLite table; the budget guard is a `count(*)` over the ledger. Adding a
  cache server for a 2.5 rps workload is infrastructure without a problem.
* **No queue.** Jobs are idempotent and re-derive their work list from the database (spec §5.2), so the queue
  would only be reordering a table scan.
* **Vercel for the UI** is free and gives the App Router its ISR/revalidate behaviour with zero ops. The API is
  not on Vercel because the ingestion process cannot live there.

### 1.1 Why the frontend never talks to CoinGecko

The key is billable and expiring; browser exposure would burn it and leak it. The browser only ever holds
`NEXT_PUBLIC_API_BASE` (a public URL with no secret). All source calls happen server-side, in the Fly process.

---

## 2. Repository layout

```
backend/
  app.py                  FastAPI app factory, CORS, error handlers, /healthz
  config.py               env parsing, budget constants, cohort thresholds
  db/
    schema.sql            the DDL from the data model doc
    migrate.py            versioned, idempotent `schema_migration` runner
    repo.py               every SQL statement; no SQL outside this module
  sources/
    endpoints.py          ENDPOINTS allowlist (the only place paths are built)
    client.py             throttle, retries, ledger, http_cache
    coingecko.py          typed wrappers: new_pools, megafilter, trending, token_pools, token_ohlcv, pool_ohlcv
  identity/
    canonical.py           canonical-pool rule, relations, confidence
    majors.py              the static major-asset table from Phase 1
  engine/
    metrics.py             §7 contracts
    cohorts.py             cells, widening ladder, percentile
  jobs/
    discover.py resolve.py observe.py freeze_mature.py cohort_snapshot.py cleanup.py
    recompute.py           offline P1 metric recomputation from stored candles (no API call)
  api/
    routes_tokens.py routes_cohort.py routes_launches.py routes_stats.py routes_search.py
  tests/                   pytest; fixtures are recorded HTTP bodies, no key required
frontend/                  Next.js App Router
  app/(marketing)/page.tsx     landing
  app/token/[mint]/page.tsx    analysis
  app/cohort/page.tsx          cohort distribution
  app/launches/page.tsx        historical discovery
  lib/api.ts                   typed client, one function per endpoint
  components/                  MetricTile, StatusBadge, CoverageBanner, PoolTable, CohortBar
scripts/                   Phase 0/1/2 research harnesses (unchanged)
research/                  Phase 0/1/2 documents (unchanged)
data/                      evidence artefacts (read-only)
```

`repo.py` owning all SQL is what makes AC14 and AC15 checkable: a static test asserts that `reserve_usd_current`
appears only in serializers, and that no module outside `endpoints.py` contains a source path literal.

---

## 3. API contract

All routes are `GET`, JSON, `Cache-Control: public, s-maxage=60, stale-while-revalidate=300` except error
responses. No auth, no cookies, no write endpoints. Numbers are returned **as stored** (ratios), with a
`display` object for the UI, so the client never re-derives a formula.

Common metric object:

```json
{
  "status": "COMPUTED",
  "value": 7.1435,
  "unit": "ratio",
  "display": "714.4%",
  "series_scope": "token",
  "bucket_ts": 1764802800,
  "bucket_at": "2026-12-04T01:00:00Z",
  "retrieved_at": "2026-12-04T02:07:11Z",
  "computed_at": "2026-12-04T02:07:12Z",
  "note": null
}
```

P1 adds four candle-derived metrics to `/v1/tokens/{mint}/metrics`. They carry `horizon = ''`, the same
`series_scope` rule as `price_change`, and the coverage that produced them:

| Field | Value | Unit | Window |
|---|---|---|---|
| `intraday_range` | `(max(high) - min(low)) / entry` | ratio | first 24h |
| `volatility` | population standard deviation of hourly log returns, **not annualised** | ratio | first 24h |
| `max_drawdown` | worst `close / running_peak - 1` (<= 0) | ratio | closed buckets, capped at 7d |
| `time_to_peak` | `peak_bucket_ts - launch_ts` (>= 0) | seconds | closed buckets, capped at 7d |

Windows are half-open: `[B(t0), B(t0) + 24h)` is 24 buckets (23 returns for volatility) and
`[B(t0), B(t0) + 7d)` is 168 buckets. The bucket at the boundary belongs to the next day and is
excluded. `python -m backend.jobs.recompute` rebuilds the four rows from stored candles only, with
no client, no key and no credit, and keeps the `retrieved_at`/`run_id` of any row it rewrites.

```json
"intraday_range": {"metric": {"status": "COMPUTED", "value": 0.35, "unit": "ratio", "display": "35.0%"},
                   "entry": 1.2e-06, "high": 2.0e-06, "low": 1.5e-06,
                   "observed_buckets": 24, "expected_buckets": 24},
"volatility":     {"metric": {"status": "COMPUTED", "value": 0.0123, "unit": "ratio",
                               "display": "1.23%/h", "note": "... not annualised ..."},
                   "returns": 23, "mean_return": 0.001, "observed_buckets": 24, "expected_buckets": 24},
"max_drawdown":   {"metric": {"status": "COMPUTED", "value": -0.75, "unit": "ratio", "display": "-75.0%"},
                   "peak": 4.0, "trough": 1.0, "peak_at": "2026-12-04T05:00:00Z",
                   "trough_at": "2026-12-04T06:00:00Z", "observed_buckets": 24, "expected_buckets": 24},
"time_to_peak":   {"metric": {"status": "COMPUTED", "value": 7200.0, "unit": "seconds", "display": "2h 00m"},
                   "peak": 3.0, "peak_at": "2026-12-04T02:00:00Z",
                   "observed_buckets": 24, "expected_buckets": 24}
```

The four blocks are always present. `observed_buckets` / `expected_buckets` are the coverage evidence and
are filled even when the status is not `COMPUTED`, which is what lets a client show "too new" and "data
gap" as different facts. `observe` writes these rows from the same series it already fetches: no new
endpoint, no new call, no new credit.

For a non-computed metric, `value`, `unit`, `display` are all `null` and `status` carries the reason:

```json
{"status": "NOT_YET_ELAPSED", "value": null, "unit": null, "display": null,
 "series_scope": "token", "bucket_ts": null, "retrieved_at": null, "computed_at": "2026-12-07T09:00:03Z",
 "note": "available 2026-12-11T00:13:20Z"}
```

### 3.1 `GET /v1/tokens/{mint}`

```json
{
  "token": {
    "mint": "4nudep46jxo3zfFX17dtVGDSrw2PGGHuVioxXLbypump",
    "symbol": "Jesus",
    "name": null,
    "launch_ts": 1764800000,
    "launch_at": "2026-12-04T00:13:20Z",
    "age_seconds": 302400,
    "state": "OBSERVING",
    "identity_confidence": "HIGH",
    "flags": [
      {"flag": "entry_partial_bucket", "detail": "launch at :13 → first bucket partial"},
      {"flag": "pool_list_truncated", "detail": "80 pools on page 1 of 3"}
    ]
  },
  "canonical_pool": {
    "address": "6QBZTrQjWFe5o57yVivdHbjizXoWRV4pw5nZ9iCSgBby",
    "dex": "pumpswap",
    "quote_class": "SOL",
    "created_ts": 1764800000,
    "reserve_usd_current": 41230.5,
    "reserve_usd_at": "2026-12-07T16:00:00Z",
    "reserve_note": "current snapshot, not at launch"
  },
  "pools": {"canonical": 1, "sibling": 12, "expansion": 67, "excluded": 0, "list_truncated": true},
  "price_change": {
    "entry": 0.0000012, "entry_ts": 1764800000,
    "1h":  {"status": "COMPUTED", "value": 0.41, "display": "41.0%", "...": "..."},
    "6h":  {"status": "COMPUTED", "value": 2.10, "display": "210.0%", "...": "..."},
    "24h": {"status": "COMPUTED", "value": 7.14, "display": "714.4%", "...": "..."},
    "7d":  {"status": "NOT_YET_ELAPSED", "value": null, "display": null, "...": "..."}
  },
  "volume": {
    "v0_partial": 182340.0, "v1": 96012.0, "v7": 15300.0, "v30": null,
    "decay": {"status": "COMPUTED", "value": 0.1594, "display": "0.16×", "series_scope": "pool",
              "note": "day+7 / day+1 on the canonical launch pool"}
  },
  "inactivity": {
    "status": "COMPUTED", "value": 0.4583, "display": "45.8% of hours",
    "observed_buckets": 24, "expected_buckets": 24
  },
  "cohort": {
    "1h":  {"status": "COMPUTED", "percentile": 83, "n_peers": 37,
            "cell": {"level": "EXACT", "horizon": "1h", "launch_day": "2026-12-04",
                     "dex": "pumpswap", "quote_class": "SOL", "widened_fields": []},
            "p50": 0.35, "p25": -0.12, "p75": 1.9},
    "24h": {"status": "INSUFFICIENT_SAMPLE", "percentile": null, "n_peers": 6, "needs": 20,
            "cell": {"level": "MONTH", "horizon": "24h", "launch_day": "2026-12-01",
                     "dex": "*", "quote_class": "*", "widened_fields": ["dex","quote_class","window"]},
            "p50": null}
  },
  "coverage": {
    "generated_at": "2026-12-07T16:05:02Z",
    "metric_sources": {
      "price_change": "networks/solana/tokens/{mint}/ohlcv/hour",
      "volume_decay": "networks/solana/pools/{pool}/ohlcv/day",
      "inactivity_24h": "networks/solana/pools/{pool}/ohlcv/hour"
    },
    "last_run": {"discover": "2026-12-07T15:30:00Z", "observe": "2026-12-07T16:00:00Z"},
    "stale": false
  }
}
```

`404` with `{"error":{"code":"TOKEN_NOT_OBSERVED","message":"...","mint":"..."}}` for an unknown mint; `422`
for a string that is not 32–44 base58 characters. A token with only `DISCOVERED` state returns `200` with
`price_change` all `UNAVAILABLE` and `state: "DISCOVERED"` — the page exists, the numbers are honestly absent.

### 3.2 `GET /v1/cohort?horizon=24h&date=2026-12-04&dex=pumpswap&quote_class=SOL`

```json
{
  "cell": {"horizon": "24h", "launch_day": "2026-12-04", "dex": "pumpswap", "quote_class": "SOL",
           "level": "EXACT", "window_start": "2026-12-04", "window_end": "2026-12-04"},
  "n_peers": 37, "n_computed": 37, "status": "COMPUTED",
  "distribution": {"p25": -0.12, "p50": 0.35, "p75": 1.90, "p90": 4.40, "min": -0.95, "max": 12.3},
  "excluded_by_status": {"UNAVAILABLE": 4, "GAP": 2, "NOT_YET_ELAPSED": 0},
  "tokens": [{"mint": "...", "symbol": "Blip", "value": 0.61}],
  "next_cursor": null
}
```

`date` is required; `dex`/`quote_class` are optional filters that only narrow. The response always reports the
level actually used, so a caller cannot silently believe it got an exact-day comparison.

### 3.3 `GET /v1/launches?date=2026-12-04&cursor=…&limit=50`

```json
{
  "date": "2026-12-04",
  "collected": true,
  "count": 214,
  "rows": [
    {"mint": "...", "symbol": "Jesus", "dex": "pumpswap", "quote_class": "SOL",
     "launch_at": "2026-12-04T00:13:20Z", "age_seconds": 302400,
     "change_1h": {"status": "COMPUTED", "value": 0.41, "display": "41.0%"},
     "change_6h": {"status": "COMPUTED", "value": 2.10, "display": "210.0%"},
     "change_24h": {"status": "GAP", "value": null},
     "cohort_level": "EXACT"}
  ],
  "next_cursor": "MjAyNi0xMi0wNHwyMTQ"
}
```

`collected: false` (with `rows: []`, `count: 0`) means **the feed did not cover that day** — distinguished from
a day with zero launches, which is `collected: true, count: 0`.

### 3.4 `GET /v1/stats`

```json
{
  "launches_observed": 4128,
  "launches_scored": 3902,
  "scored_24h": 1180,
  "peers_7d": 14,
  "peers_7d_required": 20,
  "cohort_7d_status": "ACCUMULATING",
  "coverage_since": "2026-12-01T00:00:00Z",
  "feed_healthy": true,
  "last_observe_at": "2026-12-07T16:00:00Z",
  "api": {"calls_last_hour": 412, "cap_hour": 1200, "calls_last_day": 6104, "cap_day": 12000}
}
```

### 3.5 `GET /v1/search?q=jesus`

```json
{"results": [{"mint": "...", "symbol": "Jesus", "name": null,
              "launch_at": "2026-12-04T00:13:20Z", "canonical_pool": "..."}]}
```

Mint prefix (`q` matches `mint LIKE 'q%'`) or symbol/name substring, limit 10, ordered by `launch_ts DESC`.
The client always submits the chosen **mint**; results are never merged by symbol.

### 3.6 `GET /healthz`

```json
{"ok": true, "db": {"ok": true, "mutable": true, "size_mb": 412},
 "jobs": {"discover": {"age_s": 1210, "outcome": "ok"},
          "observe":  {"age_s": 240,  "outcome": "ok"},
          "resolve":  {"age_s": 1180, "outcome": "ok"}},
 "budget": {"calls_last_hour": 412, "calls_last_day": 6104, "cap_hour": 1200, "cap_day": 12000},
 "stale": false, "version": "0.9.0"}
```

`503` when `db.ok` is false, the last `observe` is older than 2 hours, or the day cap is exhausted. The Fly
health check and the uptime monitor both read this. `stale` is a softer flag (last discover older than 90 min)
that the UI surfaces as a banner rather than a downtime alert.

---

## 4. Jobs

| Job | Cadence | Work list query | Calls per run (cap) | On failure |
|---|---|---|---|---|
| `discover` | 30 min | n/a — paged feed | ≤ 40 (3 feeds × 1–2 pages + trending) | keep partial rows, `outcome='partial'`; next run re-reads the same pages |
| `resolve` | 30 min | `SELECT ... FROM pool WHERE relation='unknown'` | ≤ 1 + pools (paged, ≤ 3 pages/token) | token stays `DISCOVERED`; retried next run |
| `observe` | hourly | `token.state='OBSERVING' AND launch_ts > now-8d AND (last_observed_at IS NULL OR last_observed_at < now-3300)` | 3 per token, **≤ 900** | per-token isolation: one failure sets `UNAVAILABLE`, never aborts the run |
| `freeze_mature` | daily 00:20Z | `state='OBSERVING' AND launch_ts <= now-8d` | ≤ 2 per token | token stays `OBSERVING`, retried tomorrow |
| `cohort_snapshot` | hourly | cells referenced by tokens launched in the last 31 days | 0 (derived) | recomputed next hour from the same candles |
| `cleanup` | daily 03:10Z | expiry/prune queries | 0 | logged, non-fatal |

Ordering inside `observe`: **oldest `last_observed_at` first**, so a run that hits the cap degrades fairly
instead of starving the newest tokens (which still have their early metrics available). The work list is
re-queried every 200 tokens, so the run picks up tokens another job resolved meanwhile.

`observe` is the only job with a hard call cap per run, and it stops *before* the cap: it checks
`calls_this_run + 3 <= 900` and remaining hourly budget, then exits `ok` with `counters.deferred = n`. Deferred
tokens are simply picked up next hour; nothing is silently dropped.

### 4.1 Forward observations (P2)

`discover` and `resolve` also write two append-only tables from the body they have already fetched:
`pool_flow_snapshot` (buys, sells, buyers, sellers, unique traders and volume for `m5…h24`, plus FDV,
market cap and base price) and `pool_reserve` (`reserve_in_usd`). No request is added and no polling
frequency changes.

* `observed_ts` is the response's fetch time, so the six windows of one body share one observation.
* `(pool_address, observed_ts, window)` and `(pool_address, observed_ts)` are the natural keys, with
  `ON CONFLICT DO NOTHING`: a cache hit, retry or rerun appends nothing.
* The write runs after the page/plan transaction in its own guarded transaction. A collection error is
  counted (`flow_failed`) and logged; it cannot roll back token, pool or candle rows.
* Retention is configured (`FLOW_RETENTION_DAYS` 14, `RESERVE_RETENTION_DAYS` 90) and applied only by
  `python -m backend.jobs.flow --prune`.
* The API exposes the newest window per key with its observation time, and the reserve change between
  the first and last stored observation, always with its coverage count. Before collection begins the
  block is `available = false`; it is never a zero.

---

## 5. CoinGecko client

### 5.1 Allowlist

`endpoints.py` is the only module with source path literals:

```python
ENDPOINTS = {
  "new_pools":      "networks/solana/new_pools",
  "megafilter":     "networks/solana/pools/megafilter",
  "trending_pools": "networks/solana/trending_pools",
  "token_pools":    "networks/solana/tokens/{mint}/pools",
  "token_ohlcv":    "networks/solana/tokens/{mint}/ohlcv/{tf}",
  "pool_ohlcv":     "networks/solana/pools/{address}/ohlcv/{tf}",
}
```

`token_ohlcv` exists for one reason: the pre-build proved the token series is the primary price series, and it
halves the cost per token versus paging pools (spec §3.1, §11.1). Nothing else is called (AC15).

### 5.2 Throttle and retries

| Parameter | Value | Basis |
|---|---|---|
| Worker concurrency | 8 | §6 measurement: 2.27 rps at 12 workers, 2.88 at 32 with 9× latency |
| Token bucket | 2.5 rps, burst 10 | stays clear of the 500/min documented limit by 3× |
| Per-host connection cap | 8 | matches workers; no head-of-line blocking |
| Timeout | connect 5s, read 20s | observed p95 latency 13s at 32 workers |
| Retry on 429 | honour `Retry-After`, else 2s, 4s, 8s, max 3 attempts | 0× 429 observed, policy is preventive |
| Retry on 5xx / timeout | 2s, 5s, 15s, max 3 attempts | exposure is the source, not the quota |
| Retry on 4xx (not 429) | none | a bad path is a bug, not a transient |
| Single-flight | per `cache_key` | two jobs never request the same bucket concurrently |

### 5.3 Cache TTL rules

| Response kind | `immutable` | TTL | Effect |
|---|---|---|---|
| OHLCV where every bucket is closed | 1 | infinite | repeat run costs 0 calls (AC16) |
| OHLCV containing the current bucket | 0 | `now + 60s` | at most one refetch per minute per series |
| Feed lists (`new_pools`, `megafilter`, `trending`) | 0 | 120s | two jobs in the same cycle share a page |
| `tokens/{mint}/pools` | 0 | 6h | pool lists grow slowly; `pool_list_truncated` is rechecked daily |
| Error responses | never cached | — | a 500 must not become a 6-hour blackout |

Cache keys are `sha256(endpoint | path | qs with sorted params)`. The writer checks `immutable=1` and skips the
insert (or skips the request entirely on read), which is how "closed bucket" is enforced once instead of in
every caller.

### 5.4 Budget guard

```
hour_cap = 1200 ; day_cap = 12000          # ≤ 2.4% of 500k/month at 1 credit per call
before each request:
    if calls_last_hour >= hour_cap  -> defer job, log budget_deferred
    if calls_last_day  >= day_cap   -> defer job, page /healthz 503 (budget)
    if run_calls + 1 > run_cap      -> stop run ok, counters.deferred
```

The caps come from `api_request` (`cache_hit=0`) because no usage header exists to read (spec §11.2). The
ledger writes `credits_assumed = 1`; reconciliation is a weekly manual comparison against the CoinGecko
dashboard, and it only ever changes the constants.

### 5.5 What the pre-build established

| Check | Result | Consequence in code |
|---|---|---|
| Equivalence (8 tokens, 32 calls) | 6/8 bit-identical; 2 within 0.65% close, 0.01% volume | token series for price; pool series for pool-scoped metrics; 1% `series_mismatch` gate |
| Usage headers (4 probes) | none — only CDN/security/timing | call-count budget, `credits_assumed=1` |
| Throughput (20 / 160 / 240 requests) | 0.80 / 2.27 / 2.88 rps, **0 × 429**, median latency 1.2 / 5.2 / 10.8 s | 8 workers, ≤2.5 rps, 20s read timeout |

---

## 6. Failure model

| Failure | Detection | Behaviour | User sees |
|---|---|---|---|
| Source 500/timeout after retries | client | metric row `UNAVAILABLE`, candles untouched, run `partial` | "API coverage missing" on that tile |
| 429 | client | backoff, run defers remainder | nothing (metrics refresh next hour) |
| Empty OHLCV for a mature window | metric engine | `UNAVAILABLE` (empty series) or `GAP` (series present, bucket absent) | distinct texts, never `0` |
| DB locked (writer contention) | `busy_timeout=5000` | one retry, then run `partial` | stale timestamp in coverage |
| Job crash mid-run | `outcome='running'` on next boot | run row closed as `failed`, job re-enters idempotently | none |
| Machine restart | Fly restarts + health check | scheduler reloads from DB, no in-memory work list | none |
| Key expired (2026-12-31) | all calls 401/403 | ingestion stops, `feed_healthy=false` | banner: "data frozen at …" |
| Volume full | `sqlite3` error + `size_mb` | read-only mode, banner | "read-only, history frozen" |

Rule: **a metric's status is the failure report.** There is no global error state that hides per-metric truth,
and no code path turns a failure into `0` (AC5).

---

## 7. Frontend architecture

* **Server Components by default.** The token page's 7 sections are server-rendered from one
  `GET /v1/tokens/{mint}`; `revalidate = 60` matches the API's `s-maxage`.
* **One typed client** (`lib/api.ts`) mirroring §3, with `status` as a discriminated union so a missing metric
  cannot be rendered as a number: `type Metric = {status:'COMPUTED', value:number, display:string} |
  {status:Exclude<Status,'COMPUTED'>, value:null, display:null}`.
* **`<MetricTile>`** renders the value or the status text; it is the only component that formats a number, so
  "insufficient comparison data (n=6, needs 20)" exists in exactly one place.
* **`<CoverageBanner>`** derives from the metric statuses it is given; it has no independent state.
* **No client-side refetch loops.** Search debounces at 250 ms; everything else is a navigation.
* **Errors:** API `404` renders the "Not observed" empty state; API `5xx` renders a retryable error with the
  last known `generated_at`, never an empty page.
* **Accessibility:** status is text, not colour; the percentile bar has an `aria-valuenow` and a text label.

Data fetching is server-side only, so the browser never sees the API's internal base URL beyond the public
`/v1` surface, and there is no request amplification from a client component tree.

---

## 8. Deployment

### 8.1 Fly.io (backend)

```toml
# fly.toml
app = "rigzy-api"
primary_region = "iad"

[build]
  dockerfile = "backend/Dockerfile"

[mounts]
  source = "rigzy_data"
  destination = "/data"

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = false      # the scheduler must keep running
  min_machines_running = 1

  [[http_service.checks]]
    path = "/healthz"
    interval = "60s"
    timeout = "5s"

[[vm]]
  size = "shared-cpu-1x"
  memory = "512mb"
```

* Exactly **one** machine. A second machine would open a second SQLite writer and a second scheduler. Scaling
  out starts with the Postgres migration, not with `fly scale count`.
* `auto_stop_machines=false`: a stopped machine stops `observe`, and a gap in accumulation is unrecoverable
  (the source will not replay a closed hourly bucket outside its window reliably — Phase 1 saw window
  narrowing).
* Secrets: `fly secrets set COINGECKO_API_KEY=…`. Never in `fly.toml`, never in the image.
* Volume: 1 GB, backed up nightly (data model §10). Region chosen once and never moved (volume-affine).
* `Dockerfile`: `python:3.12-slim`, no build toolchain, `uvicorn app:app --workers 1 --host 0.0.0.0
  --port 8000`. One uvicorn worker by design.

### 8.2 Vercel (frontend)

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Env | `API_BASE_URL` (server-side), `NEXT_PUBLIC_SITE_URL` |
| Runtime | Node 20, App Router |
| Caching | `revalidate = 60`; `/launches` and `/cohort` use `dynamic = 'force-dynamic'` (query-driven) |
| CORS on the API | explicit allowlist: the Vercel production domain + `http://localhost:3000` |
| Domains | `rigzy.xyz` → Vercel; `api.rigzy.xyz` → Fly |

`API_BASE_URL` is server-side only; the browser never needs it because all fetching happens in Server
Components. CORS is still set, narrowly, because `/launches` paginates via a route handler.

### 8.3 Environment variables

| Name | Where | Purpose |
|---|---|---|
| `COINGECKO_API_KEY` | Fly secret | source auth (`x-cg-pro-api-key`) |
| `CG_BASE_URL` | Fly | `https://pro-api.coingecko.com/api/v3/onchain` |
| `DB_PATH` | Fly | `/data/rigzy.db` |
| `BUDGET_HOUR_CAP` / `BUDGET_DAY_CAP` | Fly | `1200` / `12000` |
| `MIN_PERCENTILE_PEERS` / `MIN_MEDIAN_PEERS` / `MIN_7D_PEERS` | Fly | `20` / `10` / `20` |
| `SERIES_MISMATCH_THRESHOLD` | Fly | `0.01` |
| `API_BASE_URL` | Vercel | server-side API origin |
| `NEXT_PUBLIC_SITE_URL` | Vercel | canonical links |

`.env` is local-only and git-ignored; `.env.example` lists the names with placeholder values. No secret is ever
read into a log line, an error message, or a response body.

---

## 9. Observability

| Signal | Where | Threshold |
|---|---|---|
| `/healthz` | Fly check + free uptime monitor | 3 consecutive failures → alert email |
| Job recency | `/healthz.jobs.*.age_s` | `observe` > 2h → 503 |
| Feed staleness | `stale` flag | last `discover` > 90 min |
| Call rate | `v_api_budget` | > 80% of hour cap → log warn; 100% → defer |
| 429 count | `api_request` | any 429 in an hour → log warn with `endpoint` |
| Metric status mix | `v_launch_summary` counts by status, daily log line | `UNAVAILABLE` > 20% of a run → warn |
| Run outcome | `ingest_run` | two consecutive `failed` → alert |

Logs are single-line JSON (`ts, job, run_id, level, msg, counters`). No third-party APM: the whole system is one
process and one file, and `/healthz` plus structured logs answer every question the MVP needs. If a paid
monitor is ever added, it reads `/healthz` — no code change.

---

## 10. Security

| Concern | Mitigation |
|---|---|
| Key leakage | server-side only; `fly secrets`; never logged; `.env` git-ignored; no key in the image layer |
| Abuse of the public API | per-IP in-process token bucket (60 rpm, burst 20) on `/v1/*`; JSON error 429; cheap because responses are cached |
| Injection | bound parameters only in `repo.py`; no string interpolation of mint/date/dex |
| Path traversal / SSRF | caller input fills `{mint}`/`{address}` only after base58 validation; `ENDPOINTS` pins the host and path prefix |
| Malformed input | mint validated 32–44 base58 before any DB query; dates validated `YYYY-MM-DD`; `limit` clamped 1–100 |
| CORS | allowlist, no wildcard, no credentials |
| Data exposure | public data only; no accounts, no PII, nothing to breach |
| Dependency surface | FastAPI, uvicorn, httpx, APScheduler, pytest — five direct dependencies, pinned |

There is no authentication because there is nothing private: every response is derived from public market data.
That is a deliberate scope decision (spec §1.2), and it is why the read API can be public and cached.

---

## 11. Performance targets

| Path | Target | How it is met |
|---|---|---|
| `/v1/tokens/{mint}` cold from cache | < 800 ms p95 (AC17) | 6 indexed lookups + 2 views on a ≤500 MB file; no joins across `candle` in the read path |
| `observe` for 300 tokens | < 40 min | 900 calls at 2.5 rps = 6 min of network, the rest is writes |
| Discovery cycle | < 3 min | ≤ 40 calls |
| `/v1/launches` page | < 200 ms | `v_launch_summary` + `(launch_day)` index + keyset cursor |
| Cohort recompute | < 5 s | one indexed scan over `metric` per cell |

The read path never aggregates `candle` in a request; that work happens in `observe` and is stored in `metric`.
This is the single most important performance decision: it converts a per-request scan into a per-hour one.

---

## 12. What this architecture deliberately does not have

| Absent | Why | Cost of adding later |
|---|---|---|
| message queue | jobs are idempotent and DB-driven | low, but no measured need |
| Redis / CDN cache tier | SQLite cache + HTTP `s-maxage` | low |
| read replicas | one file, WAL readers | requires Postgres |
| container orchestration | one machine | Postgres first |
| feature flags | one deploy target | n/a |
| GraphQL | 5 fixed read shapes | would hide the status union |
| websockets / live push | hourly data; 60 s revalidate is the resolution | medium |
| background worker service | scheduler shares the process | medium |

Each absence is a decision the spec's scope already justifies; none of them is needed to satisfy AC1–AC18.

---

## 13. Architecture-level risks

| Risk | Effect | Mitigation |
|---|---|---|
| Single machine = single point of failure | API + ingestion down together | Fly restarts on health failure; volume persists; 30 min of downtime costs no data (the scheduler re-derives) |
| SQLite write contention between `observe` and reads | occasional latency spike | WAL, `busy_timeout`, one writer, batched transactional writes per token (≤ 200 candles in one transaction) |
| Key expiry 2026-12-31 | ingestion stops permanently | banner + read-only mode; budget a paid plan; document the date in the runbook |
| Vercel ↔ Fly latency | slower TTFB for the UI | co-locate regions (`iad` ↔ Vercel `iad1`) |
| Hourly gaps when the machine is down | missing candles for that hour | `include_empty_intervals=true` plus `GAP` status make the hole visible rather than filled; the source's own retention is the limit |
