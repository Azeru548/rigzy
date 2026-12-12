# Rigzy — Analytics Expansion Capability Audit

**Repository:** `Azeru548/rigzy` @ `aa71287` ("Add M8 scheduler, deployment config, backups and health split")
**Audit date:** 2026-12-11
**Mode:** read-only. No application code, schema, migration or configuration was changed. No live API request was made and no CoinGecko credit was spent. Every fact below comes from the repository, the committed research documents, `data/feasibility/` evidence, or a read-only SQL query against `var/soak/m8_soak.db`.

---

## 0. Executive summary

**The shortest path is not a new data source. It is using what the existing three calls already return.**

Five findings drive the whole roadmap:

1. **The subscription is the real ceiling, and it expires in 20 days.** The Analyst entitlement attached to this project expires **2026-12-31** `[DOCUMENTED, PHASE_2_ARCHITECTURE §1, MVP_SPEC §12]`. Every capability below assumes a paid Analyst plan after that date. This is a decision, not a task.
2. **One call per token-hour already returns far more than the schema stores.** The pool list feeds the pipeline already consumes carry `transactions` (buys/sells/buyers/sellers for m5…h24), `volume_usd` (m5…h24), `fdv_usd`, `market_cap_usd`, `price_change_percentage` and `base_token_price_usd` `[VERIFIED — decoded from `http_cache` in the local database]`. Today the parser keeps only `reserve_in_usd` and a transient `volume_usd.h24` used to break a canonical-pool tie. Nothing else is persisted.
3. **Stored history is shallow, so most "new" metrics have no data yet.** The database holds **2,442 candles** for 191 tokens — about 11 hourly buckets per observed token. The `observe` job fetches only 8 days of hourly history (`HOURLY_WINDOW_DAYS = 8`) and 9 days daily. **No token has 30 days of hourly candles** `[VERIFIED — read-only query]`. Any metric with a lookback longer than 8 days needs an ingestion change, not a formula.
4. **A useful analytics set needs zero new endpoints and zero new calls:** volatility, drawdown, time-to-peak, active-hour share beyond 24h, and per-pool volume shares all come from `candle` rows the system already writes. They need new metric names, and that is where the real cost sits (see §8).
5. **Historical liquidity cannot be added cheaply, and should not be claimed.** `reserve_in_usd` is a point-in-time field only; `liquidity_events` is DEX-dependent and starts May 2026 `[VERIFIED, PHASE_0 §4.3, §5.5]`. Solana RPC or DEX event reconstruction is possible in principle but is new infrastructure with a large backfill cost (§6). The honest alternative is a **forward-only reserve series** starting now, built from data the feeds already return.

**Recommended order:** (P0) decide the plan; (P1) extend the observed window and add candle-derived metrics; (P2) persist the rolling flow fields as a forward snapshot; (P3) only then evaluate trades and minute-level data. Details in §9.

---

## 1. What exists today

### 1.1 Pipeline, in one line

```
discover (30m) → resolve (30m) → observe (1h) → cohort_snapshot (1h)   [backend/jobs/schedule.py]
```

`ingest_run` rows guard overlap, a `running` row older than 2 h is closed as `failed` (`error='abandoned: …'`), and freshness is read from the newest `ok` run `[VERIFIED — backend/jobs/schedule.py:INTERVALS, reclaim_abandoned, is_due]`. Backups run daily via the SQLite online backup API.

### 1.2 The API client

`backend/sources/client.py` is the only transport. It is deliberately generic and is **not** the bottleneck for expansion:

| Property | Value | Consequence for new work |
|---|---|---|
| Endpoint access | `ENDPOINTS` allowlist, `build_path()` refuses unknown keys | a new endpoint is one line in `endpoints.py` plus one wrapper method; no client change |
| Concurrency / rate | 8 workers, 2.5 rps, burst 1 | a new high-volume job must share this limiter, not add its own |
| Retries | 429 honours `Retry-After`; 5xx 2/5/15 s; 4xx never | unchanged |
| Cache | `http_cache`; closed-bucket OHLCV immutable | widening a fetch window costs **one** extra call per series, not one per run |
| Ledger | one `api_request` row per attempt, `credits_assumed=1` | every new capability is measurable against the budget guard before it ships |
| Budget | 1,200/hour, 12,000/day (`_assert_budget` raises `BudgetExhausted`) | hard stop exists; a new job cannot silently overspend |

### 1.3 Integrated endpoints (all exercised in production by this repository)

| Key | Path | Used by | Evidence |
|---|---|---|---|
| `new_pools` | `networks/solana/new_pools` | discover | 10 calls, all 200 |
| `pools` | `networks/solana/pools` | allowlisted, **not used** by any job | 0 calls |
| `trending_pools` | `networks/solana/trending_pools` | discover | 5 calls, all 200 |
| `megafilter` | `pools/megafilter` | discover | 10 calls, all 200 |
| `token_pools` | `networks/solana/tokens/{mint}/pools` | resolve | 243 calls, all 200 |
| `pool_detail` | `networks/solana/pools/{address}` | allowlisted, **not used** by any job (list data is enough) | 0 calls |
| `token_ohlcv` | `networks/solana/tokens/{mint}/ohlcv/{hour,day}` | observe | 274 calls, all 200 |
| `pool_ohlcv` | `networks/solana/pools/{address}/ohlcv/{hour,day}` | observe | 548 calls, all 200 |

`[VERIFIED — `api_request` grouped by endpoint and status in `var/soak/m8_soak.db`: 1,090 rows, 0 × 429, 0 × 4xx, 0 × 5xx]`.

Only `hour` and `day` are allowlisted (`ALLOWED_TIMEFRAMES`). `minute`/`second` exist in the source `[DOCUMENTED, PHASE_0 §1]` but were never exercised by this project — they remain `[UNKNOWN]` here.

### 1.4 Storage: what the schema can and cannot hold

| Table | Holds | Expansion relevance |
|---|---|---|
| `token` | mint, symbol, name, launch_ts/day, canonical_pool, state, confidence, counters | no volume/liquidity/flow columns at all |
| `pool` | address, mint, dex, quote class, `created_ts`, relation, `reserve_usd_current`, `reserve_usd_at` | **single** reserve snapshot; no history table |
| `candle` | `(scope, subject, timeframe, bucket_ts)` → o/h/l/c/volume, `is_closed` | already has high/low — volatility metrics need no new ingestion |
| `metric` | `(mint, metric, horizon)` → status/value + provenance | metric name is a **CHECK list of 3** |
| `metric_component` | auditable inputs, name is a CHECK list of 8 | new components need a migration |
| `cohort_cell`, `cohort_snapshot` | distributions and frozen per-token comparisons | price_change only (`METRIC = "price_change"`) |
| `api_request`, `http_cache`, `ingest_run` | cost, cache, runs | capacity pressure comes from `http_cache` |

### 1.5 Engines

* **`backend/engine/metrics.py`** — pure functions over candles: `price_change` (4 horizons), `volume_decay` (day+7/day+1), `inactivity_24h`, `series_mismatch`. Every result carries a status; `COMPUTED` is the only status with a value. Gates are structural (`now < launch_ts + horizon + 1h`).
* **`backend/engine/cohorts.py`** — cell key `horizon|launch_day|dex|quote_class`, five-rung widening ladder, percentile `(less + 0.5·equal)/n`, minimums 20 peers (7d also 20), Hyndman–Fan type 7 quantiles.
* **`backend/jobs/cohort_snapshot.py`** — writes a frozen snapshot per `(mint, horizon, snapshot_at)`; `METRIC = "price_change"` is hard-coded, so no other metric is benchmarked today.

### 1.6 Read API

`GET /api/tokens/{mint}`, `/metrics`, `/benchmarks`, plus `/health`, `/healthz`, `/health/ingestion`. There is **no search endpoint and no history/launch-list endpoint**: the landing page's search resolves a mint against the database. The frontend renders one token page, a landing page, and empty/error states.

---

## 2. Verified limits vs assumptions

The distinction matters: the roadmap below prices capabilities on the conservative reading.

| Item | Status | Detail |
|---|---|---|
| Analyst rate ceiling 500 calls/min | `[DOCUMENTED]` | never approached; measured 0.80 / 2.27 / 2.88 rps with **0 × 429** |
| Credits per call | `[UNKNOWN]` | no usage header exists; the ledger assumes **1 credit per request** |
| Monthly allowance 500k | `[DOCUMENTED]` | budget caps keep usage ≤ 2.4 % |
| Hourly OHLCV depth | `[VERIFIED]` | Analyst reached ≥ 14 months back with `before_timestamp`; keyless mirror capped at 6 months |
| Per-call OHLCV limit | `[VERIFIED]` | `limit ≤ 1000` per call; `include_empty_intervals` narrows the window on old pools |
| `trades` / `trades/range` | `[VERIFIED 200]` | Analyst-only params (`trading_period`, `cursor`, `per_page=300`); `range` requires `from`/`to`, ≤ 30 days, epoch seconds; ordering is **newest-first** |
| `liquidity_events` | `[VERIFIED 200 and 400]` | 400 "not tracked for this network or DEX" on 3 of 12 pools; history from May 2026 `[DOCUMENTED]` |
| `pools/megafilter` | `[VERIFIED 200]` | documented as Analyst+; works with the current key |
| Token-wide trades | `[DOCUMENTED Analyst+, NOT exercised]` | do not plan on it without a probe |
| Token-wide OHLCV | `[VERIFIED in this repo]` | `token_ohlcv` is the primary price series — **cross-pool price already exists** |
| `minute` / `second` OHLCV | `[DOCUMENTED, NOT exercised]` | unknown behaviour at launch for new pools |
| Holders / top traders / pool `info` | `[DOCUMENTED, NOT exercised]` | listed in Phase 0 as Analyst+; unproven here |
| Plan expiry | `[DOCUMENTED]` | **2026-12-31** |
| Data floor for old pools | `[VERIFIED]` | first candle 28–38 days after creation for some >200-day pools; cause `[UNKNOWN]` |

**Rule for this audit:** a capability is "available" only if this repository has actually seen it return 200. Everything else is labelled as needing a probe first.

---

## 3. Endpoints that exist but are unused

| Endpoint | What it would give | Historical? | Cost | Verdict |
|---|---|---|---|---|
| `pool_ohlcv` / `token_ohlcv` **`minute`** | launch-minute price action | yes, within the call window | 1 call/series, unproven | **Probe first** (P3) |
| `pools` (volume-ranked) | established markets, high-volume cohort for calibration | rolling list | 1 call/page | optional; never for backfill |
| `pool_detail` | live reserve, rolling volume, rolling transactions, FDV | current only | 1 call/pool | redundant — the list feed already returns these |
| `trades` | last ≤ 300 trades, or 24 h | **newest-first tail only** | 1 call/page | cheap tail sample, cannot describe launch |
| `trades/range` | trades in a ≤ 30-day window | yes, but paged from newest backwards | ~390 pages for one busy launch day | **expensive**; sampled use only |
| `liquidity_events` | add/remove events | May 2026 floor, DEX-dependent | ≤ 50/page | unreliable; net flow only, no absolute reserve |
| `pools/{addr}/info`, `tokens/{addr}/info` | GT score, holders, launchpad details | current only | 1 call | unproven here; do not plan on it |
| `search/pools` | search | rolling | 1 call | not needed: Rigzy searches its own store |

**Nothing in this table is required for the recommended roadmap.**

---

## 4. Data the pipeline already receives and throws away

This is the single largest cheap win, and it needs no new endpoint.

`http_cache` holds full feed bodies. One decoded `new_pools` row `[VERIFIED]`:

```json
{
  "address": "...", "name": "… / SOL", "pool_created_at": "…",
  "base_token_price_usd": "...", "quote_token_price_usd": "...",
  "fdv_usd": "...", "market_cap_usd": null, "reserve_in_usd": "...",
  "price_change_percentage": {"m5": "...", "h1": "...", "h6": "...", "h24": "..."},
  "volume_usd": {"m5": "...", "m15": "...", "m30": "...", "h1": "...", "h6": "...", "h24": "..."},
  "transactions": {
    "m5":  {"buys": 36, "sells": 30, "buyers": 9, "sellers": 5, "unique_traders": 9},
    "h1":  {...}, "h6": {...}, "h24": {...}
  }
}
```

`backend/jobs/pool_records.py` parses only `reserve_in_usd` (persisted) and `volume_usd.h24` (used for the canonical-pool tie-break, never stored). The `transactions` block is not read at all.

**Consequences**

* A **buy/sell split and trade count for the trailing 24 h** is already inside calls Rigzy pays for. But it is a *rolling window relative to the call time*, not history: storing one value per run builds history only from the day collection starts.
* The same applies to FDV, market cap, current price and rolling volume — all "now" values, all cheap to snapshot, none recoverable retroactively.

---

## 5. Current data reality check (read-only measurement)

`var/soak/m8_soak.db`, the M8 soak database:

| Metric | Value |
|---|---|
| tokens / pools / candles / metric rows | 191 / 656 / 2,442 / 792 |
| candle coverage | 131 token-hour subjects, 132 pool-hour and 132 pool-day subjects |
| hourly span per subject | oldest 2026-12-01, newest now — but ~11 buckets per observed token |
| tokens with ≥ 1 COMPUTED price metric | 40 |
| tokens older than 8 days | 22 |
| tokens with ≥ 30 days of hourly candles | **0** |
| zero-volume candles | 466 of 2,442 |
| pools with a stored reserve snapshot | 656 (all, single value, `reserve_usd_at` = first sighting) |
| cohort cells | 7 (5 × `1h` COMPUTED, 6h and 24h `INSUFFICIENT_SAMPLE`) |
| API calls / 429s | 1,090 / 0 |
| DB size | 5.8 MB, of which `http_cache` ≈ 2.5 MB |

**Interpretation.** The pipeline is healthy and cheap (≈ 3 calls per token per observation, ≈ 1,090 calls for 191 tokens over the soak). The analytics ceiling today is **data depth, not code**: with ~11 stored hours per token, no metric beyond the current four can be populated for most rows. Anything the roadmap promises must state when its data begins to exist.

---

## 6. Can historical liquidity be reconstructed? (question 6)

**Short answer: not from this repository, and not cheaply from anywhere.** Split by source:

### 6.1 Solana RPC (`getAccountInfo`, `getSignaturesForAddress`, `getTransaction`)

To rebuild a pool's reserve at a past instant you need every liquidity-changing instruction for that pool account, then replay vault balances:

* **RPC alone cannot page deep history.** `getSignaturesForAddress` walks backwards but the retention of transaction details depends on the node/provider; an archive-grade provider is required for months of history.
* **No pool→owner-program index exists on stock RPC.** Locating "every add/remove for this pool" means scanning the DEX program's transactions and filtering — tens of thousands of transactions per day network-wide.
* **Practical cost:** a commercial gRPC/streaming provider (Helius, Triton, Yellowstone) plus a backfill job, plus a new store. For a 300-token/day pipeline this is a large, ongoing bill and a second pipeline.

`[VERIFIED — no RPC client, no Helius/Triton/Dexscreener/Birdeye dependency exists anywhere in this repository; `grep` for those names returns only incidental data strings]`.

### 6.2 DEX-specific events

`liquidity_events` is the only event source in the existing entitlement, and Phase 0 found it returns **400 for several DEXes** and only from **May 2026** `[VERIFIED]`. Even where it works it yields *flows*, not an absolute reserve, so a ratio at `t0` cannot be recovered.

### 6.3 The honest option: a forward-only reserve series

Cheapest and defensible: store `reserve_in_usd` **every time the feed is already fetched** (discover/resolve touch each pool repeatedly), into a new append-only table. From that moment a true "liquidity change since Rigzy started watching" metric exists.

* Cost: **0 extra calls**, one insert per pool per run.
* Limit: no value exists at `t0`; the series starts when collection starts. It cannot produce "initial liquidity" or "liquidity retention at 24 h" for tokens seen before collection begins.
* Spec impact: MVP rule R6 forbids turning *current* reserve into *historical* liquidity. A repeated forward observation is a different thing, but it is a deliberate amendment to R6 and must be written into the spec, not slipped in.

**Recommendation:** do 6.3, do not do 6.1/6.2.

---

## 7. Capability catalogue

Legend — **Data**: S = stored, N = needs new ingestion from an existing endpoint, E = needs external infrastructure.
Complexity: **S** ≤ 1 day, **M** 2–4 days, **L** > 1 week, for one developer in this codebase.

### C1 — Intraday range and volatility (no new ingestion)

| Field | Value |
|---|---|
| Source | `candle` rows already stored (hour, token and pool scope) |
| Fields | `high`, `low`, `open`, `close`, `volume_usd` |
| History | as deep as stored candles — currently ~11 h/token; 8 days once a token is observed for its full window |
| Credits | **0** |
| Storage | 0 new rows (metric + components only) |
| Method | `range_share_24h = (max(high) − min(low)) / entry_open`; a volatility proxy from hourly log returns (stdev, not annualised); all statuses reused (`GAP`, `INSUFFICIENT_WINDOW`, `NOT_YET_ELAPSED`) |
| Schema | new `metric.metric` member(s) + components → **migration 3** |
| Complexity | S–M |
| Depends on | nothing |

### C2 — Drawdown and time-to-peak since launch

| Field | Value |
|---|---|
| Source | stored hourly token (or pool) candles |
| Fields | close, high, low per bucket |
| History | same as C1 |
| Credits | **0** |
| Storage | metric rows only |
| Method | `peak_ts = argmax(close)`, `drawdown_from_peak = close_t / peak − 1`, `time_to_peak = peak_ts − launch_ts`. Status `INSUFFICIENT_WINDOW` before 12 buckets, matching `inactivity_24h` |
| Schema | migration 3 for the metric names |
| Complexity | S |
| Depends on | C1's migration |

### C3 — Active-hour share beyond 24 h (extend, do not replace)

| Field | Value |
|---|---|
| Source | stored pool hourly candles |
| Fields | `volume_usd` per bucket; `is_closed` |
| History | current window only; needs the wider window of C6 to be useful at 7d/30d |
| Credits | **0** |
| Storage | metric rows |
| Method | share of zero-volume closed buckets over `[launch, min(now, launch+X)]` for X ∈ {24 h, 7 d, 30 d}. `inactivity_24h` stays untouched for compatibility; the new rows are separate horizons |
| Schema | new metric members with horizon values (`7d`, `30d`) → migration 3 (the `horizon` CHECK currently allows `1h,6h,24h,7d` only, and non-price metrics must have `''`) |
| Complexity | M — the horizon CHECK coupling is the awkward part |
| Depends on | C6 |

### C4 — Volume decay at day+30

| Field | Value |
|---|---|
| Source | `pool_ohlcv` **day**, already fetched |
| Fields | daily `volume_usd` |
| History | `v30` is already collected as a component whenever the bucket exists; the gate is `now >= launch + 8d` |
| Credits | **0** for tokens younger than 9 days; **1 extra day-call** per token to reach day+30 |
| Storage | negligible |
| Method | reuse `volume_decay` with a day+30 numerator (`day+30 / day+1`), keep day 0 partial and excluded |
| Schema | migration 3 (new metric or new component usage) |
| Complexity | S |
| Depends on | C6 |

### C5 — Rolling trade flow and buy/sell split (forward only)

| Field | Value |
|---|---|
| Source | `new_pools`, `megafilter`, `trending_pools`, `token_pools` — **responses already paid for** |
| Fields | `transactions.{m5,m15,m30,h1,h6,h24}.{buys,sells,buyers,sellers,unique_traders}`, `volume_usd.*`, `fdv_usd`, `market_cap_usd`, `base_token_price_usd` |
| History | **none retroactively**; one snapshot per observation from the day it ships |
| Credits | **0** |
| Storage | new append-only table, ~1 row per pool per run: `< 200 B` × 656 pools × 48 runs/day ≈ 6 MB/day at current scale — needs pruning or hourly bucketing |
| Method | store the rolling windows with their observation timestamp; never label them "launch-window". Buyer/seller counts let a "unique traders per hour" series exist later |
| Schema | new table `pool_flow_snapshot` (+ index), or a generic `observation_snapshot` |
| Complexity | M — mostly a new writer in `discover`/`observe` and a retention rule |
| Depends on | nothing; decision needed on retention |

### C6 — Wider observation window (the enabler)

| Field | Value |
|---|---|
| Source | the three existing `observe` calls |
| Fields | unchanged |
| History | `HOURLY_WINDOW_DAYS = 8` → e.g. 30 (timeframe `hour`, limit 1000 covers 41 days) and `DAILY_WINDOW_DAYS = 9` → e.g. 35 |
| Credits | **+1 call per series on the first run after the change**, then 0 forever (closed buckets are immutable and cached). Steady state stays at 3 calls/token/pass |
| Storage | **the dominant cost**: 30 d × 24 = 720 hourly token candles + 720 pool candles + 30 daily, ≈ 1,470 rows/token. At 150–250 B/row (estimate incl. index) that is **220–370 KB per token**. 300 tokens/day × 30 days ≈ **2–3.3 GB** — larger than the current 1 GB volume |
| Method | widen the constants; no formula change |
| Schema | none |
| Complexity | S to change, **M to make capacity-safe** (retention, or a cheaper candle encoding, or exclude short-lived tokens) |
| Depends on | a capacity decision; see §8.4 |

### C7 — Volume/liquidity share across a token's pools

| Field | Value |
|---|---|
| Source | stored pool day candles for canonical + sibling + expansion pools |
| Fields | `volume_usd` per pool per day |
| History | only for pools the pipeline has observed. Today `observe` fetches the canonical pool only; sibling pools have list metadata but no candles |
| Credits | 1 call/pool/observation if you widen observation to siblings; ~1 call per sibling per day if daily only |
| Storage | daily candles only: 30 rows/token/pool/month — cheap |
| Method | share of a token's total volume held by the canonical pool per day. Requires `series_scope='pool'` candles per pool address, which the schema already supports |
| Schema | none (candle PK already allows any pool subject) |
| Complexity | M |
| Depends on | C6 for depth; a new `observe` branch for sibling pools |

### C8 — Launch-window buy/sell (trades)

| Field | Value |
|---|---|
| Source | `trades/range` |
| Fields | `kind`, `volume_in_usd`, `block_timestamp`, `tx_from_address` |
| History | complete in principle, **newest-first**, ≤ 30-day window, 300/page |
| Credits | **hundreds of calls per busy pool-day** (Phase 0 measured ~390 pages for one launch day); 500 pools ≈ 39 % of the monthly allowance |
| Storage | a trades table (new) or derived counters; either way a new append-only store |
| Method | page backwards from `t = to` until `t <= launch + 24h`, count buys/sells and sums. Must record `coverage` so a truncated backfill is never reported as complete |
| Schema | new table + new metric/flag members |
| Complexity | L |
| Depends on | plan headroom, a resumable backfill design, and an honest coverage label |

### C9 — Minute-level launch behaviour

| Field | Value |
|---|---|
| Source | `token_ohlcv`/`pool_ohlcv` with `timeframe=minute` |
| Fields | o/h/l/c/volume per minute |
| History | `[UNKNOWN]` — never exercised by this project; `include_empty_intervals` behaviour at minute granularity is unproven |
| Credits | ~1–2 calls/token (1000-minute limit) |
| Storage | 1,440 rows/token for the first day — expensive per token |
| Method | "first 60 minutes" metrics: price at +5/+15/+60 min, share of first-hour volume |
| Schema | `candle.timeframe` CHECK only allows `hour`,`day` → rebuild of `candle` (PK part of the constraint) |
| Complexity | M if the probe passes, **stop if it fails** |
| Depends on | **a probe first** (see §10) |

### C10 — Cross-pool / token-wide price

**Already done.** `token_ohlcv` is the primary price series and is cross-pool by construction; `series_mismatch` compares it with the canonical pool at a 1 % tolerance. No work needed. Any claim that Rigzy lacks token-level price would be wrong.

### C11 — Cohort benchmarks for metrics other than price

| Field | Value |
|---|---|
| Source | stored `metric` rows |
| Fields | any new metric with a `COMPUTED` status |
| History | limited by data depth |
| Credits | **0** |
| Storage | `cohort_cell` / `cohort_snapshot` rows |
| Method | generalise `cohort_snapshot.METRIC` from a constant to a parameter; cells already key on horizon, day, DEX, quote class |
| Schema | `cohort_cell.horizon` CHECK is price-era; a volume cohort needs either a `metric` column (migration, table rebuild) or separate cells. Also `cohort_snapshot` unique key `(mint, horizon, snapshot_at)` collides across metrics |
| Complexity | M–L |
| Depends on | C1/C3 + a schema decision |

### C12 — Liquidity series (forward)

See §6.3. Source: existing feeds; **0 credits**; new `pool_reserve` table; method = store `reserve_usd_current` per observation with its timestamp; complexity M.

### C13 — Holders, creator history, wallet quality, risk scores

**Out of scope and out of the current entitlement.** Requires token-info endpoints `[DOCUMENTED, unproven]`, indexer data, or RPC graph analysis. Explicitly excluded by MVP §1.2 (no AI scoring, no arbitrary risk scores), which this audit does not reopen.

---

## 8. Cross-cutting constraints any roadmap must respect

### 8.1 Adding a metric is a schema migration, not a config value

`metric.metric` is `CHECK (metric IN ('price_change','volume_decay','inactivity_24h'))`; `metric.horizon` allows only `'','1h','6h','24h','7d'` with the rule "price_change ⟺ non-empty horizon"; `metric_component.name` and `token_flag.flag` are fixed lists; `ingest_run.job` allows six names. SQLite cannot alter a CHECK constraint, so each expansion is a **table rebuild inside a transaction** (`CREATE new → INSERT SELECT → DROP → RENAME`) in a new `Migration(3, …)`.

Additionally `backend/tests/test_schema.py` compares the live DDL against `research/PHASE_2_DATA_MODEL.md` **line for line**, and `test_constraints.py` asserts that unknown metric names and component names are rejected. So a metric addition requires, in one change: a migration file, a data-model doc update, updated test expectations, and an engine function. Budget a day per new metric family, not an hour.

### 8.2 Invariants that must survive

* A failed request is never a zero; an absent bucket is never a zero (`GAP` ≠ `0`).
* `COMPUTED` is the only status with a value; the API never formats a number for a non-computed row.
* Closed candles are immutable; source time and retrieval time stay separate.
* Cohorts never impute, never publish below the peer minimum, and always record the widening level.
* No symbol-based identity; mint only.
* The key is server-side only; no endpoint path outside `endpoints.py`.

### 8.3 Budget arithmetic

At 3 calls/token/observation and 1,200 calls/hour, the hourly cap supports **≈ 400 token-observations/hour**. Today's `observe` runs hourly with 8 workers at 2.5 rps ≈ 9,000 calls/hour theoretical but the cap stops it at 1,200. Any new per-token call multiplies against this ceiling: C7 (siblings) and C8 (trades) both compete directly with the existing budget.

### 8.4 Capacity

* `http_cache` is the current largest table (2.5 MB of 5.8 MB) and it stores full response bodies; it grows with every distinct query.
* C6 alone can push the database past a 1 GB volume (see its storage row). Mitigations, cheapest first: prune `http_cache` more aggressively; shorten `is_closed=1` candle retention for tokens past maturity; store hourly candles only for the 8-day scoring window and daily beyond it. **Do not** widen the window before one of these exists.
* Estimated 150–250 B per candle row including index is an **estimate** — measure it with `PRAGMA page_count` before and after a controlled backfill on a copy.

### 8.5 Plan dependency

Nothing in this audit is worth building into a dead key. Analyst expires 2026-12-31. Options: buy Analyst, degrade to the keyless mirror (6-month history, ~30 calls/min, no `megafilter`/`trades/range`/`liquidity_events`), or freeze ingestion and keep serving stored history read-only (the code already reports this state through `/health/ingestion` → 503).

---

## 9. Prioritized roadmap

Each step is independently shippable and leaves the system in a valid state.

### P0 — Decide the plan (no code, 1 day)

1. Confirm the entitlement after 2026-12-31 (paid Analyst vs keyless fallback).
2. Measure one real candle row size on a DB copy; decide the retention policy for `candle` and `http_cache`.
3. Freeze the analytics promise in writing: what Rigzy can say on day 1 of a launch, day 8, day 30.

*Exit criterion:* a decision paragraph in the spec and a capacity number, not a number in a slide.

### P1 — Candle-derived analytics (no new endpoints, no new credits)

4. **C6a** — raise `HOURLY_WINDOW_DAYS` to 30 **only after** a retention rule exists; keep 3 calls/token/pass.
5. **C1 + C2** — intraday range, volatility proxy, drawdown, time-to-peak (migration 3).
6. **C4** — day+30 volume decay.
7. **C3** — active-hour share at 7 d / 30 d.
8. Surface the new metrics in `/api/tokens/{mint}/metrics` and the token page with the **existing** status vocabulary.

*Exit criterion:* a token observed for 8 days shows populated range/drawdown rows with honest statuses on younger tokens.

### P2 — Forward flow and reserve series (0 extra credits, new tables)

9. **C5** — `pool_flow_snapshot`: rolling buys/sells/volume/FDV per observation, with a retention rule.
10. **C12** — `pool_reserve`: reserve snapshot per observation (spec amendment to R6 required).
11. Add one honest aggregate: "traders per hour" and "buy share of trades (rolling 24 h)" — labelled as rolling, never as launch-window.

*Exit criterion:* two weeks of flow/reserve history exists and a chart plots it without claiming pre-collection history.

### P3 — Expensive or unproven

12. **Probe `minute` OHLCV** on 3 fresh pools (≈ 6 calls, budget-safe). Only then consider **C9**, and only at `aggregate=5`.
13. **C7** — sibling-pool daily candles for volume share (1 call/pool/day).
14. **C8** — launch-window trades backfill for a **small, labelled sample**; never cohort-wide.
15. **C11** — volume/volatility cohort benchmarks once ≥ 20 peers have the metric.

*Exit criterion:* each item is either shipped with coverage labels or explicitly rejected in writing.

### Do not build

* Historical liquidity from RPC (§6.1) — new infrastructure for a metric the spec forbids.
* `liquidity_events`-based retention — 400s and a May-2026 floor.
* Cohort-wide launch-window buy/sell — ~390 calls per busy pool-day.
* AI scores, risk ratings, predictions — excluded by MVP §1.2.
* A message queue, Redis, or a second database for any of the above.

---

## 10. Open questions (to answer with probes, not assumptions)

| # | Question | Cost to answer | Why it matters |
|---|---|---|---|
| 1 | Does `minute` OHLCV return usable candles for a < 6 h pool, with `aggregate=1` and `aggregate=5`? | ~6 calls | gates all minute-level launch metrics |
| 2 | Does `include_empty_intervals=true` narrow a 30-day hourly window the same way it narrows daily? | ~3 calls | decides whether gap-filling needs chunking |
| 3 | Are `tokens/{addr}/info` / `pools/{addr}/info` reachable with this key today? | ~2 calls | holders/launchpad features are unproven |
| 4 | Does the plan recharge rate match 1 credit/call? | 0 (dashboard) | the whole budget model rests on an assumption |
| 5 | What is the real bytes-per-candle row? | 0 (local copy) | decides C6 headroom |
| 6 | Does `trades/range` still page newest-first for a 24 h window with `per_page=300`? | ~2 calls | confirms the C8 cost estimate |

All six are cheap and can be run in one bounded batch inside the existing budget cap. **None were run in this audit.**

---

## 11. Summary table of the recommended set

| Capability | Data | Credits | Schema change | Complexity |
|---|---|---|---|---|
| C1 intraday range / volatility | S | 0 | migration 3 | S–M |
| C2 drawdown / time-to-peak | S | 0 | migration 3 | S |
| C3 active-hour 7d / 30d | S | 0 | migration 3 | M |
| C4 day+30 volume decay | S | 0 | migration 3 | S |
| C5 rolling flow snapshot | N (already paid bodies) | 0 | new table | M |
| C6 wider window | N (same endpoints) | +1/series once | none | S → M with capacity |
| C7 sibling volume share | N | 1/pool/day | none | M |
| C9 minute-level launch | N (unproven) | 1–2/token | `candle` rebuild | M |
| C8 launch-window trades | N | ~390/pool-day | new table | L |
| C11 non-price cohorts | S | 0 | `cohort_*` rebuild | M–L |
| C12 reserve series | N (already paid) | 0 | new table + spec amendment | M |
| Liquidity history via RPC | E | n/a | n/a | **rejected** |

---

## Appendix A — How each claim was checked

* Client, allowlist, cache, ledger, budget: `backend/sources/client.py`, `backend/sources/endpoints.py`, `backend/sources/coingecko.py`, `backend/config.py`.
* Schema and constraints: `backend/db/schema.sql`, `backend/db/migrations.py`, `backend/tests/test_constraints.py`, `backend/tests/test_schema.py`.
* Jobs and scheduler: `backend/jobs/{discover,resolve,observe,cohort_snapshot,schedule,pool_records,canonical}.py`.
* Engines: `backend/engine/{metrics,cohorts}.py`.
* Read path: `backend/api/routes_tokens.py`, `backend/db/repo.py`.
* Research and evidence: `research/PHASE_0_DATA_FEASIBILITY.md`, `research/PHASE_2_{ARCHITECTURE,MVP_SPEC,DATA_MODEL}.md`, `data/feasibility/analyst/`.
* Live database facts: read-only SQL against `var/soak/m8_soak.db` (`mode=ro`), covering row counts, candle coverage, metric statuses, endpoint/status counts, and one decoded `new_pools` body from `http_cache`.

## Appendix B — What this audit did not do

* No API request; `api_request` was not written to.
* No file under `backend/`, `frontend/`, `scripts/` or `fly.toml` changed.
* No schema, migration or configuration change.
* No probe of `minute` OHLCV, `pool_detail`, `info` endpoints or `trades`.
* No claim about subscription features beyond what this repository has observed returning 200.
