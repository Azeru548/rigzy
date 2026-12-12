# Phase 2 — Rigzy MVP Specification

**Project:** Rigzy — Solana token launch intelligence
**Status:** Implementation specification for MVP, derived from Phase 0 (`PROCEED WITH REDUCED SCOPE`) and Phase 1 (`PROCEED TO MVP`).
**Date:** 2026-12-07
**Companion documents:** `PHASE_2_ARCHITECTURE.md` (system design), `PHASE_2_DATA_MODEL.md` (schema + ingestion state).

Phase 0 and Phase 1 reports and evidence are unchanged by this document. Pre-build verification results
are recorded in `data/phase2/prebuild/` and summarised in §11.

Evidence tags: `[VERIFIED]` observed in recorded API responses · `[DOCUMENTED]` CoinGecko docs · `[UNKNOWN]` not established · `[BLOCKER]` cannot be built as specified.

---

## 1. Product statement

A user pastes a Solana token mint and gets a defensible answer to *"how did this launch perform, and how
does it compare to comparable launches?"* — with the data gaps stated, not hidden.

The product makes one promise and keeps it: **launch-relative performance computed from real candle data,
with explicit coverage and confidence on every number.**

### 1.1 In scope (MVP)

1. Verified launch identity: mint, canonical launch pool, launch timestamp, sibling/expansion pools.
2. Price performance at 1h, 6h and 24h from the launch price.
3. Historical volume behaviour: day-0 partial, day+1, day+7 and the day+7/day+1 decay ratio.
4. Observed inactivity: share of flat hours in the first 24h.
5. Comparison against comparable launches at the same age (cohort percentiles).
6. Explicit data coverage and confidence limitations per metric.
7. A historical discovery view: launches observed, grouped by UTC launch day.

### 1.2 Out of scope (do not build)

Wallet connection, trading, portfolio, accounts/OAuth, AI scoring or predictions, liquidity retention,
historical buy/sell retention, trade-count retention, cross-DEX volume aggregation, minute/second
granularity, alerts, charts beyond a simple series, mobile app, i18n.

**7d benchmarking is accumulating, not live.** 7d metrics are computed only for cohorts that have aged
8 days, and are shown as "accumulating (n/20 peers)" until a minimum peer count exists (§6.4).

---

## 2. Non-negotiable rules

| # | Rule | Enforcement point |
|---|---|---|
| R1 | Mint address is the only token identity. Symbols are display-only, never keys, never matching. | `token.mint` PK; `pool.mint` FK; no unique index on symbol |
| R2 | Pools are market records belonging to a token, never separate tokens. | `pool` table + `relation` enum |
| R3 | Canonical launch pool = earliest `pool_created_at`, tie-break highest 24h volume, then address ascending. | single function `resolve_canonical_pool()`; Phase 1 §4.4 |
| R4 | Sibling pools (≤24h after launch) and expansion pools (>24h) are preserved as market history, never as new launch events. | `pool.relation` |
| R5 | Never identify or group tokens by symbol. | review gate |
| R6 | Current `reserve_in_usd` is never used as, or converted into, historical/initial liquidity. **Amended in P2:** a *forward* reserve observation is stored each time a feed already returns one (`pool_reserve`), and may be compared only with later observations from the same series. No value exists before collection began, none is extrapolated backwards, and the series is not initial liquidity. | no column named `liquidity` anywhere; `pool.reserve_usd_current` stays display-only; `pool_reserve` is an observation log keyed by `(pool_address, observed_ts)` |
| R7 | No liquidity retention metric. | metric enum has no such member; the reserve display is a change between two observations, labelled as such |
| R8 | No historical buy/sell or trade-count retention. **Amended in P2:** the source's own rolling windows (`m5…h24`) are stored as observations (`pool_flow_snapshot`) at the instant the body was fetched. Individual trades are still not fetched or reconstructed, and a rolling window is never presented as a launch-window value. | no `trades` call; `pool_flow_snapshot` stores window counts only |
| R9 | Only endpoints exercised in Phase 0/1 or Phase 2 pre-build may be called. | `ENDPOINTS` allowlist module; CI test asserts no other path is constructed |
| R10 | A failed request never becomes a zero, a null-as-zero, or a silent gap. | `status` enum on every metric (§7) |
| R11 | Source timestamps and retrieval timestamps are stored separately. | `bucket_ts`/`created_at` vs `retrieved_at` |
| R12 | API failures are tracked apart from genuine missing data. | `failure` table vs `status='GAP'` |
| R13 | Ingestion is idempotent. | natural-key upserts + `run_id` provenance |

---

## 3. Data sources (allowlist)

Only these paths may be used by the MVP `[VERIFIED]` in Phase 0/1 unless marked.

| Purpose | Endpoint | Cost/call | Notes |
|---|---|---|---|
| Discovery (fresh) | `GET /networks/solana/new_pools?page=` | 1 | 20/page, 48h window `[DOCUMENTED]` |
| Discovery (volume-ranked) | `GET /networks/solana/pools?page=` | 1 | source of established markets — must be age-filtered |
| Discovery (momentum) | `GET /networks/solana/trending_pools?page=` | 1 | optional |
| Discovery (creation-sorted) | `GET /pools/megafilter?sort=pool_created_at_desc&page=` | 1 | Analyst+; used for fresh pools only, never for age backfill |
| Token → pools | `GET /networks/solana/tokens/{mint}/pools?page=` | 1 | 20/page; page cap is a floor, record it |
| Pool detail | `GET /networks/solana/pools/{address}` | 1 | only for token/quote resolution when list data is insufficient |
| Price series (token) | `GET /networks/solana/tokens/{mint}/ohlcv/{hour,day}` | 1 | **primary price series** (§5.1) |
| Price + volume series (pool) | `GET /networks/solana/pools/{pool}/ohlcv/{hour,day}` | 1 | **pool-scoped** volume/inactivity, and equivalence check |

Excluded: `liquidity_events` (400 on several DEXes; May-2026 floor), `trades`/`trades/range` (newest-first,
300/page, ~6.2h/page on busy pools), `minute`/`second` OHLCV (16.7h and 25min per page), pool/token `/info`
and `/search` (not needed for the MVP loop), any endpoint not in the table above.

### 3.1 Series choice, resolved by the pre-build test

Phase 1 §7.2 left token-wide vs canonical-pool series equivalence `[UNKNOWN]`. It is now measured
(`data/phase2/prebuild/equivalence.csv`, 8 tokens chosen for the *highest* pool counts — the worst case):

| Token | Pools | Hourly overlap | Max relative close diff | Volume ratio | Verdict |
|---|---|---|---|---|---|
| `Jesus` | 80 | 84/84 | 0.0 | 1.000000 | EQUIVALENT |
| `Blip` | 29 | 29/29 | 6.5e-3 | 1.000090 | DIVERGENT |
| `Suzy` | 26 | 77/77 | 0.0 | 1.000000 | EQUIVALENT |
| `MINT` | 5 | 31/31 | 0.0 | 1.000000 | EQUIVALENT |
| `ACR` | 5 | 38/38 | 3.0e-4 | 1.000042 | DIVERGENT |
| `MEMESTONK` | 3 | 42/42 | 0.0 | 1.000000 | EQUIVALENT |
| `GEP` | 2 | 18/18 | 0.0 | 1.000000 | EQUIVALENT |
| `qrBTC` | 2 | 35/35 | 0.0 | 1.000000 | EQUIVALENT |

**6/8 bit-identical; 2/8 differ by ≤0.65% on close with volume equal to 1e-4.** `[VERIFIED]`
No token-wide series was *missing* any candle the pool series had.

**Decision.** Token-wide OHLCV is the primary price series (one call per token, independent of pool
selection being correct). It is *not* a volume aggregator — the ratio of 1.0000 in all 8 tokens proves it
returns the same primary-pool volume, so it must not be read as cross-pool volume. Consequence:

* price change → token-wide hourly series;
* pool-scoped volume decay and inactivity → canonical-pool hourly/daily series;
* every scored token records `series_mismatch` when hourly closes disagree by >1.0%, and the pool series
  becomes authoritative for price when it does (§7.6).

3 calls per scored token: `tokens/{mint}/ohlcv/hour`, `pools/{pool}/ohlcv/hour`, `pools/{pool}/ohlcv/day`.
`[VERIFIED]` cost model.

---

## 4. Identity and canonical launch pool

### 4.1 Resolution algorithm (deterministic, no heuristics beyond stated ones)

```
INPUT: a pool record with base_mint, quote_mint, dex, pool_created_at

1. major(leg) := mint in KNOWN_MAJORS
              or symbol(leg).upper() in MAJOR_SYMBOLS
              or symbol(leg).upper() matches /^USD[A-Z0-9]{0,3}$/   (stablecoins)
              or leg appears as the quote leg in >= 3 pools seen today   (frequency heuristic, logged)

2. if major(base) and major(quote):        -> pool is a MARKET PAIR, not a launch. stop.
3. if major(base) and not major(quote):    -> launched_mint = quote_mint, direction = "quote"
4. else:                                   -> launched_mint = base_mint, direction = "base"

5. pools(mint) := tokens/{mint}/pools pages 1..N (N<=3) union already-known pools
6. launch_pool  := argmin(pool_created_at) over pools(mint)
                   tie-break: max volume_usd.h24, then address ascending
7. launch_ts    := pool_created_at(launch_pool)
8. relation(pool):
       pool is launch_pool                       -> "launch"
       created <= launch_ts + 24h                -> "sibling"
       created  > launch_ts + 24h                -> "later"
9. if launch_ts is older than 30d and the token was only found via /pools or /trending_pools:
       classify as "established_backfill", excluded from the new-launch feed (kept for history)
```

`[VERIFIED]` in Phase 1: this recovers the true launch pool in 3/12 cases where discovery alone returned
a later pool, and excludes 25.5% of discovered pools that are not launches.

### 4.2 Identity confidence

| Level | Condition |
|---|---|
| `HIGH` | launch_pool resolved from a non-capped `tokens/{mint}/pools` response (last page < 20 rows) |
| `MEDIUM` | pool list hit the page cap (count is a floor) but the earliest pool is on page 1 |
| `LOW` | mint resolved only from discovery data (no expansion call succeeded) |

`LOW` tokens are stored but are not scored into cohorts until resolution succeeds.

### 4.3 Symbol handling

Symbols are display strings from `pool.name` ("SYM / QUOTE"). They are stored, never used as keys, never
used for matching, and never used to decide two tokens are the same. Phase 1 saw 12 distinct mints named
`POPPY` in a single snapshot; dedupe is by mint only.

---

## 5. Observation acquisition

### 5.1 Windows

For token `T` with launch `t0`:

| Series | Window requested | Purpose |
|---|---|---|
| token hour | `[t0, min(t0+8d, now)]`, `include_empty_intervals=true` | price at 1h/6h/24h/7d, equivalence check |
| pool hour | same | observed inactivity (pool-scoped), equivalence check |
| pool day | `[t0, min(t0+9d, now)]`, `include_empty_intervals=true` | day+1/day+7 volume, volume decay |

`before_timestamp` is **always** `min(target, now)`; a future timestamp returns a recency-biased slice
`[VERIFIED]`, Phase 1 bug fixed there.

### 5.2 Schedule

| Job | Cadence | Scope |
|---|---|---|
| `discover` | 30 min | `new_pools` p1–p2, `megafilter` p1–p2, `trending_pools` p1 |
| `resolve` | 30 min (after discover) | each new pool → launched mint → `tokens/{mint}/pools` p1–p3 |
| `observe` | hourly | tokens with `age <= 8d` and `last_observed_at < now-55min` |
| `freeze_mature` | daily 00:20 UTC | tokens crossing 8d: final 7d + volume decay, then frozen |
| `cohort_snapshot` | hourly | recompute cohort cells for the last 31 launch days |
| `cleanup` | daily | prune HTTP cache > 7d, drop observations of excluded pools |

Every job is restart-safe: it re-derives work from the database, not from in-memory state.

### 5.3 Budget guard

Measured throughput (see §11.3): sequential 0.8 rps; 12 workers 2.27 rps; 32 workers 2.88 rps with 10.8s
median latency. Design point: **8 workers, ≤ 2.5 rps, hard cap 1,200 calls/hour and 12,000 calls/day**
(~2.4% of the documented 500k/month). Discovery paged only when the previous page was full.

---

## 6. Cohort engine

### 6.1 Cohort keys

```
age_bucket   : ("<1h","1-6h","6-24h","1-3d","3-7d","7-30d")     from now - t0
horizon      : ("1h","6h","24h","7d")                            the metric being ranked
launch_day   : UTC date of t0                                    the launch period
dex          : canonical pool's dex                              pool type
quote_class  : "SOL" | "STABLE" | "OTHER"                        from the canonical pool's quote leg
availability : the metric's status on the peer                   (COMPUTED peers only enter a distribution)
```

Cell id: `horizon|launch_day|dex|quote_class`.

**Initial liquidity is not a matching key.** No historical reserve series exists; `reserve_in_usd` is a
current snapshot and `liquidity_events` is DEX-dependent. Phase 1 §8.4 records this as a `[BLOCKER]`,
and the MVP honours it by omitting the criterion entirely — no proxy, no current-liquidity substitution.

### 6.2 Peer selection and the widening ladder

Peers for a target token at horizon `h`:

1. same `launch_day`, same `dex`, same `quote_class`, status `COMPUTED` at `h`;
2. else drop `dex`;
3. else drop `quote_class`;
4. else widen `launch_day` to the containing 7-day window;
5. else widen to the containing calendar month;
6. else no cohort result.

Each widening step is reported to the client (`cohort.level`, `cohort.widened_fields`) so the UI can say
what it compared against.

### 6.3 Minimum sample sizes

| Constant | Value | Effect below it |
|---|---|---|
| `MIN_PERCENTILE_PEERS` | 20 | no percentile is shown; raw value + "insufficient comparison data" |
| `MIN_MEDIAN_PEERS` | 10 | no peer median is shown |
| `MIN_7D_PEERS` | 20 | 7d shown as "accumulating (n/20)" |

Rationale `[VERIFIED]`: one Phase 1 snapshot produced only 19 mature (≥1d) launch tokens, and only 3 that
were ≥8 days old. A percentile on n=3 is noise, so the threshold is deliberately above the observed
per-snapshot supply — cohorts tighten as the accumulator runs.

### 6.4 7d maturity gate

A token's 7d metric requires `now >= t0 + 7d + 1h`. A 7d *percentile* additionally requires
`>= MIN_7D_PEERS` peers at 7d. Until then the API returns `status="NOT_YET_ELAPSED"` (token) or
`cohort.status="ACCUMULATING"` with `n_peers` — never a placeholder number.

---

## 7. Metric contracts

Notation: `t0` = `token.launch_ts`; `B(x)` = UTC hour bucket containing `x` (floor to hour, epoch seconds);
`D(x)` = UTC day bucket. All series are fetched with `include_empty_intervals=true`.

Every metric row carries: `status`, `value` (nullable), `series_scope` (`token`|`pool`), `bucket_ts`,
`retrieved_at`, `computed_at`, `note`.

### 7.1 Status enum (single vocabulary, used everywhere)

| Status | Meaning | Renders as |
|---|---|---|
| `COMPUTED` | value derived from observed candles | the value |
| `NOT_YET_ELAPSED` | `now` is earlier than the horizon + one closed bucket | "not yet available" |
| `INSUFFICIENT_WINDOW` | fewer than 12 hourly buckets exist in the window | "too new to measure" |
| `GAP` | window is mature but the horizon bucket is absent from an existing series | "data gap" |
| `UNAVAILABLE` | request failed or the series came back empty | "API coverage missing" |
| `UNDEFINED_BASIS` | the entry price is missing or ≤ 1e-8 (ratio undefined) | "price basis unavailable" |
| `NOT_COMPUTABLE_NO_DAY1_VOLUME` | day+1 volume is zero, so a ratio does not exist | "no day-1 volume" |

`UNAVAILABLE` and `GAP` are never `0`. `NOT_YET_ELAPSED` is never "missing data".

### 7.2 Price change

```
entry      := open( first hourly candle with ts >= B(t0) )          series_scope = token
target(h)  := close( candle covering t0 + h )                        h ∈ {1h, 6h, 24h, 7d}
price_change(h) := (target(h) / entry) - 1                           unit: ratio; API returns percent
```

| Condition | Status |
|---|---|
| `now < t0 + h + 1h` | `NOT_YET_ELAPSED` |
| `entry` absent | `UNAVAILABLE` |
| `entry <= 1e-8` | `UNDEFINED_BASIS` (Phase 1 saw a +884,975% case from a near-zero entry) |
| series present, target bucket absent | `GAP` |
| request failed / empty series | `UNAVAILABLE` |

Edge cases: the launch bucket is partial (a token created at :59 has seconds in its first bucket), so 1h
is measured bucket-open → bucket-close of the launch hour; recorded as `entry_partial_bucket=true`.
A flat hour with no trades is a real 0.00% (`COMPUTED`), *not* a gap — distinguishing them is exactly why
`include_empty_intervals=true` is mandatory.

### 7.3 Volume decay

```
V(k) := sum(volume of pool daily candles whose day == D(t0) + k)      series_scope = pool
volume_decay := V(7) / V(1)                                          unit: ratio (0..∞)
```

Also stored: `v0_partial` (day-0, partial by construction, never in the ratio), `v1`, `v7`, `v30` when
available.

| Condition | Status |
|---|---|
| `age < 8d` | `NOT_YET_ELAPSED` |
| `V(1) == 0` | `NOT_COMPUTABLE_NO_DAY1_VOLUME` |
| `V(1)` or `V(7)` bucket absent | `GAP` |
| fetch failed | `UNAVAILABLE` |

Scope caveat: v1 is **pool-scoped**, so a token that migrated venues will show decay at the launch pool.
That is stated in the UI ("volume measured on the canonical launch pool"). Cross-pool aggregation is out
of scope because token-wide volume was measured to equal the primary pool's volume, not a sum (§3.1).

### 7.4 Observed inactivity

```
buckets := pool hourly candles with B(t0) <= ts < min(t0 + 24h, now)
inactivity_24h := |{b : volume(b) == 0}| / |buckets|                  unit: ratio 0..1
```

| Condition | Status |
|---|---|
| `|buckets| < 12` | `INSUFFICIENT_WINDOW` |
| `|buckets| < 0.9 × expected` | `GAP` |
| fetch failed | `UNAVAILABLE` |
| otherwise | `COMPUTED` (`0.0` is a valid, meaningful result) |

`activity_24h := 1 - inactivity_24h` is derived for display only and inherits the same status.

### 7.5 Cohort percentile

```
peers   := COMPUTED values for cell (h, launch_day, dex, quote_class) after the ladder (§6.2), excluding the target
n       := |peers|
less    := count(p < v);  equal := count(p == v)
percentile := (less + 0.5 * equal) / n        unit: 0..1, reported as 0..100 integer
```

| Condition | Status |
|---|---|
| `n < MIN_PERCENTILE_PEERS (20)` | `INSUFFICIENT_SAMPLE` (no percentile; raw metric only) |
| `n >= 20` | `COMPUTED` |
| peer metric values not `COMPUTED` | excluded from `peers`, counted in `cohort.excluded_by_status` |

Never rank on `UNAVAILABLE`/`GAP` peers, and never impute. Ties are handled by the 0.5 weight so the
percentile is deterministic under permutation.

### 7.6 Series mismatch flag

```
mismatch := max over overlapping hourly buckets of |pool_close - token_close| / max(both) > 0.01
```
When true: `metric.series_scope` switches to `pool`, `token.flags += "series_mismatch"`, and the token's
confidence drops one level. `[VERIFIED]` 2/8 tokens in the pre-build triggered a >0 deviation but only at
0.65% — the 1% gate keeps them on the token series.

### 7.7 Intraday range

```
entry    := open( first hourly candle with ts >= B(t0) )            series_scope per §7.6
buckets  := hourly candles with B(t0) <= ts < B(t0) + 24h           exactly 24 buckets
intraday_range := (max(high) - min(low)) / entry                     unit: ratio (0..∞)
```

The window is half-open. `B(t0) + 24h` itself is the first bucket of day 2 and is **not** included;
a 25-bucket reading would add an hour that belongs to the next day. The gate follows the bucket,
not the launch second: the 24th bucket closes at `B(t0) + 24h`, so that instant is when the value
exists.

| Condition | Status |
|---|---|
| `now < B(t0) + 24h` | `NOT_YET_ELAPSED` |
| `entry` absent | `UNAVAILABLE` |
| `entry <= 1e-8` | `UNDEFINED_BASIS` |
| fewer than 0.9 × 24 buckets with a usable high and low | `GAP` |
| fetch failed / empty series | `UNAVAILABLE` |

The value states how wide the first day traded, as a multiple of the launch-hour open. Highs and lows
come from the stored candles; a bucket without them counts as unobserved, never as a zero-width range.

### 7.8 Volatility (not annualised)

```
r_i := ln(close_i / close_i-1)     for closed buckets exactly 1h apart in the first 24h
volatility := sqrt( sum((r_i - mean(r))^2) / n )                     unit: ratio (hourly)
```

A complete first day holds 24 closes and therefore **23** returns. The close at `B(t0) + 24h` is
outside the window: adding it would create a 24th return and shift the measure.

This is the **population** standard deviation of hourly log returns. It is **not annualised** and it is
not a forecast of future price movement; the stored note says so, and the API label says `per hour`.

| Condition | Status |
|---|---|
| `now < B(t0) + 24h` | `NOT_YET_ELAPSED` |
| fewer than 0.9 × 24 buckets with a positive close | `GAP` |
| fewer than 0.9 × 23 hourly log returns | `GAP` |
| fewer than 2 returns | `INSUFFICIENT_WINDOW` |
| fetch failed | `UNAVAILABLE` |

A hole breaks the return that spans it: the engine never turns a 2-hour change into a 1-hour return.

### 7.9 Maximum drawdown

```
buckets := closed hourly candles with B(t0) <= ts < min(B(t0) + 7d, one hour after the last closed bucket)
max_drawdown := min over buckets of ( close_i / max(close_0..close_i) - 1 )    unit: ratio (<= 0)
```

The cap is 168 buckets (7 days). `B(t0) + 7d` is the first bucket of day 8 and is excluded, exactly
as `B(t0) + 24h` is excluded above. The most recent bucket is the last **closed** one; the still-open
bucket is never read, so a peak cannot move after the fact for the same closed data.

A peak always precedes its trough by construction. `0.0` is a real result: the window was measured and
no decline was observed.

| Condition | Status |
|---|---|
| fewer than 12 closed buckets | `INSUFFICIENT_WINDOW` |
| fewer than 0.9 × expected buckets with a close | `GAP` |
| fetch failed | `UNAVAILABLE` |

The window is capped at 7 days and grows until then, so a value is always the drawdown of the window
its `note` names — never a claim about the token's whole life. The still-open bucket is excluded.

### 7.10 Time to peak

```
time_to_peak := bucket_ts( argmax(close) ) - t0      floored at 0          unit: seconds
```

Same window and gates as §7.9. Ties keep the earliest bucket, so the value is deterministic. A launch
inside the launch hour can put the peak bucket start before `t0`, which floors to `0` rather than a
negative duration. The value stops changing after 7 days; it is a description of observed data, not a
prediction.

---

## 8. MVP experience

### 8.1 Landing page (`/`)

* One input: "Paste a Solana token mint". Client-side validation: base58, 32–44 chars; a wrong-length
  string is rejected before any request.
* Three live counters from `GET /v1/stats`: launches observed, launches scored, cohort maturity (7d peers).
* A short "what this is / what this is not" block: measured from candle data; no liquidity claims; no
  buy/sell split; 7d accumulates.
* Latest 20 launches observed (mint, age, 1h if computed, DEX) — links into the analysis page.

### 8.2 Token search (`/token?mint=…` or the landing input)

Mint is the only accepted identity. Optional convenience: `GET /v1/search?q=` matches a mint prefix or a
symbol/name substring, returning `{mint, symbol, name, launch_ts, canonical_pool}` rows — the UI always
submits the chosen **mint**, and the result page never merges two tokens by symbol.

Unknown mint → explicit empty state: "Not observed. Rigzy sees launches from its own discovery feed; a
token that launched before the feed started, or never traded, may be absent." No fabricated page.

### 8.3 Token analysis page (`/token/{mint}`)

Sections, in this order:

1. **Identity**: mint (copyable, truncated), symbol (display only), DEX, launch timestamp (UTC + relative
   age), canonical pool address, pool count with sibling/expansion breakdown, identity confidence badge.
2. **Performance**: 1h / 6h / 24h / 7d price change tiles. Each tile shows the value *or* its status text,
   plus entry price and the two timestamps (`t0` and `t0+h`).
3. **Volume behaviour**: day-0 (partial), day+1, day+7, and the decay ratio with its status.
4. **Inactivity**: `inactivity_24h` with `observed/expected` hour counts.
5. **Cohort comparison**: percentile per horizon with the cohort definition in words ("launches on
   2026-12-04 · pumpswap · SOL-quoted · n=37"), plus median and IQR. Below threshold: "insufficient
   comparison data (n=6, needs 20)".
6. **Data coverage**: per-metric table of status, series scope, source endpoint, `retrieved_at`, and any
   token flags. This is a first-class section, not a footnote.
7. **Pools**: canonical, sibling, expansion — address, DEX, created_at, current reserve (labelled
   "current, not at launch").

### 8.4 Cohort comparison view (`/cohort?horizon=24h&date=YYYY-MM-DD`)

A distribution table for one cell: n, p25/p50/p75/p90, and the token list with values. Reached from the
analysis page. Justified because it makes the percentile auditable.

### 8.5 Historical discovery view (`/launches?date=`)

Justified: the accumulator is the product's memory, and it is the only honest way to show 7d over time.
Table of launches for a UTC day: mint, symbol, DEX, quote class, age, 1h/6h/24h status+value, cohort
level. Server-paginated. Dates with no data are labelled "not collected" (not "zero launches").

### 8.6 Coverage banner rules

* Any `UNAVAILABLE`/`GAP` metric on the page → amber banner: "Some metrics are missing; each tile states
  its own reason."
* `identity_confidence != HIGH` → badge on identity.
* `series_mismatch` → note on performance.
* 7d not matured → grey tile "accumulating (n/20 peers)".

No global "AI confidence score" — confidence is a per-metric property, never a single invented number.

---

## 9. Acceptance criteria

| ID | Criterion | Verification |
|---|---|---|
| AC1 | Every displayed token is keyed by mint; two mints sharing a symbol never merge | seed fixture with two `POPPY` mints → two distinct pages |
| AC2 | Canonical pool is the earliest-created pool for the mint, ties broken deterministically | fixture with 3 pools created minutes apart → lowest timestamp wins; repeat run identical |
| AC3 | Sibling pools ≤24h and expansion pools >24h are labelled and never counted as launches | fixture; `/v1/launches` counts 1 |
| AC4 | 1h/6h/24h computed from the launch price for a mature token, matching Phase 1 values | replay Phase 1 `coverage.csv` rows for 3 tokens, assert within 1e-6 |
| AC5 | A failed request yields `UNAVAILABLE`, never `0` | mock 500 on the token series → tile shows "API coverage missing", value null |
| AC6 | A token younger than the horizon yields `NOT_YET_ELAPSED` | synthetic clock |
| AC7 | Inactivity uses filled buckets and reports observed/expected | assert `observed/expected` present whenever status is `COMPUTED` |
| AC8 | Volume decay refuses a zero day+1 volume | fixture with `V(1)=0` → `NOT_COMPUTABLE_NO_DAY1_VOLUME` |
| AC9 | Percentile is absent below 20 peers and says so | cohort fixture n=6 → `INSUFFICIENT_SAMPLE`, no percentile field |
| AC10 | Percentile equals the reference computation on a fixture | hand-computed vector, exact match |
| AC11 | 7d is gated until maturity | token aged 6d → `NOT_YET_ELAPSED`; cohort → `ACCUMULATING` |
| AC12 | Ingestion is idempotent | run `observe` twice → identical row counts, one row per (mint, horizon) |
| AC13 | Source vs retrieval timestamps are distinct and both stored | query assertion |
| AC14 | No metric reads `pool.reserve_usd_current` | static check over code |
| AC15 | Only allowlisted endpoints are called | test scans for path construction outside `ENDPOINTS` |
| AC16 | Cached repeat of a closed bucket costs 0 API calls | run twice → `api_request` count unchanged |
| AC17 | Cold page for a scored token responds < 800ms p95 from cache | local benchmark |
| AC18 | Discovery run stays under the budget cap | `ingest_run.counters.calls <= 1200` |

---

## 10. Dependency graph and milestones

```
M0 schema+skeleton ─┬─> M1 coingecko client & cache ─┬─> M2 discovery ──> M3 resolve/canonical ─┐
                    │                               └─> M5 metrics ─────────────────────────┐  │
                    └─> M4 API read layer (fixtures)                                          │  │
                                                                                              v  v
                                                              M6 cohort engine ──> M7 UI ──> M8 deploy/hardening
```

| Milestone | Deliverable | Depends on | Acceptance |
|---|---|---|---|
| **M0** | SQLite schema (Phase 2 data model), migrations, `ENDPOINTS` allowlist, config | — | AC12, AC15 preconditions; `pytest` green |
| **M1** | CoinGecko client: throttle, retries, 429, ledger to `api_request`, `http_cache` with closed-bucket immutability | M0 | AC16; ledger row per call |
| **M2** | `discover` job: new_pools/megafilter/trending, pool upsert, age classification | M1 | ≥100 pools in one run; excluded pools labelled |
| **M3** | `resolve` job: launched mint, majors table, `tokens/{mint}/pools`, canonical rule, relations | M2 | AC2, AC3; reproduces Phase 1's 3/12 corrections |
| **M4** | Read API on fixtures: `/v1/tokens/{mint}`, `/v1/launches`, `/v1/stats`, `/v1/search` | M0 | contract tests; no live key needed |
| **M5** | `observe` job + metric engine: 1h/6h/24h, volume decay, inactivity, statuses | M1, M3 | AC4–AC8, AC13, AC14 |
| **M6** | Cohort engine: cells, ladder, percentiles, 7d gate | M5 | AC9–AC11 |
| **M7** | UI: landing, token page, cohort view, launches view, coverage banner | M4, M6 | AC1, AC17 |
| **M8** | Deploy: Fly.io + Vercel, scheduled jobs, health, budget guard, runbook | M7 | AC18; 24h soak |

Critical path: M0 → M1 → M2 → M3 → M5 → M6 → M7 → M8. M4 can run in parallel with M2/M3 on fixtures.

---

## 11. Pre-build checks (resolved)

### 11.1 Numerical equivalence — **resolved, conditionally adopted**

8 tokens (highest pool counts first), hourly and daily, same window, 32 calls: **6 bit-identical, 2 within
0.65% close and 0.01% volume**. No missing candles. Decision in §3.1: token series for price, pool series
for pool-scoped metrics, `series_mismatch` gate at 1%, and pool series wins on mismatch.
Evidence: `data/phase2/prebuild/equivalence.csv`.

### 11.2 Credit consumption per endpoint — **`[UNKNOWN]`, contained**

No credit/rate/quota header is exposed: the full response-header list from 4 probes
(`/ping`, pool detail, OHLCV, token pools) contains **no** usage field — only CDN/security/timing headers
(`x-request-id`, `x-runtime`, `cf-ray`, …). `[VERIFIED]` `data/phase2/prebuild/limits_headers.json`.

Containment:
* assume **1 credit per request** (the most conservative reading) and cap consumption by call count, not
  by a credit counter we cannot see;
* budget: ≤1,200 calls/hour, ≤12,000 calls/day (≤2.4% of 500k/month at 1:1);
* reconcile weekly against the CoinGecko dashboard; if the observed rate differs, only the caps change;
* the client writes `credits_assumed = 1` per ledger row, explicitly marked as an assumption.

### 11.3 Actual limits under the Analyst entitlement — **measured to the practical ceiling**

| Configuration | Requests | Achieved rps | 429s | Median latency |
|---|---|---|---|---|
| sequential | 20 | 0.80 | 0 | 1,191 ms |
| 12 workers | 160 | 2.27 | 0 | 5,150 ms |
| 32 workers | 240 | 2.88 | 0 | 10,777 ms |

`[VERIFIED]`. 480 burst requests, zero `429`. The documented 500/min (8.33 rps) was **never approached**:
throughput is latency-bound, and beyond ~2.3 rps the server's per-request latency degrades ~9× for a 27%
throughput gain. Design point: 8 workers, ≤2.5 rps, single-flight per endpoint.

Remaining `[UNKNOWN]`: whether a 429 is reachable at all from one host, and whether the hackathon
entitlement differs from the documented Analyst plan. Both are non-blocking because the design never
exceeds 2.5 rps. The dated risk remains: the key expires **2026-12-31**.

---

## 12. Remaining risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| 1 | Analyst key expires 2026-12-31, data layer dies | certain | fatal | budget a paid Analyst plan; document the dependency on the landing page footer; keep the keyless backend as a degraded read-only fallback (6-month history) |
| 2 | 7d cohorts stay thin (needs 8d accumulation × 20 peers) | high | feature gap | ship 1h/6h/24h first; 7d gated and labelled; seed by running the collector from day 0 of the build |
| 3 | Discovery is activity-ranked → survivorship bias in cohort stats | certain | misleading percentiles | state the cohort's provenance ("discovered via Rigzy's feed"); never publish absolute failure rates |
| 4 | Token-wide series ≠ pool series for some tokens | low (2/8, ≤0.65%) | small numeric error | 1% gate + pool fallback (§7.6) |
| 5 | Volume decay is pool-scoped, misleading after migration | medium | partial metric | label scope; migration chain (`launchpad_details`) recorded as a flag, not a metric |
| 6 | Near-zero entry prices make ratio metrics explode | high | nonsense outliers | `UNDEFINED_BASIS`; medians/percentiles only, never means |
| 7 | Pool page cap understates pool count (1/12 hit 80) | medium | incomplete pool list | `pool_list_truncated` flag; identity `MEDIUM`; earliest pool is on page 1 so launch_ts is unaffected |
| 8 | Credit accounting is invisible | certain | budget surprise | conservative 1:1 assumption, hard caps, weekly reconciliation |
| 9 | `include_empty_intervals` window narrowing on old pools (Phase 0 §4.6) | low | gaps for >6-month tokens | MVP only scores launches ≤30d old; old tokens are display-only |
| 10 | Solo-dev scope creep | high | deadline | §1.2 out-of-scope list is a hard gate; M8 is deploy, not features |

---

## 13. Concrete MVP implementation sequence

Ordered, each step ends in a green check. Total ≈ 9 working blocks for one developer.

1. **M0 — skeleton (½ day).** `backend/` FastAPI app, `backend/db/schema.sql` from Phase 2 data model,
   migration runner, `backend/config.py`, `backend/sources/endpoints.py` (allowlist), pytest harness.
   *Check:* `pytest -q` green; schema loads into a temp SQLite file.
2. **M1 — client (½ day).** `backend/sources/client.py`: env key, 8-worker pool, token bucket at 2.5 rps,
   retries (429 → `Retry-After`, 5xx → 2/5/15s), ledger writes, `http_cache` with closed-bucket
   immutability. *Check:* replay 20 known requests twice → second run makes 0 network calls.
3. **M2 — discovery (1 day).** `jobs/discover.py` using the Phase 1 rules; store pools with
   `relation='unknown'` until resolution. *Check:* one run ingests ≥100 pools; `ingest_run.counters`
   shows calls and skips.
4. **M3 — resolution (1 day).** `jobs/resolve.py`: majors table (from Phase 1), launched-mint logic,
   `tokens/{mint}/pools`, canonical rule, relations, identity confidence. *Check:* AC2, AC3; re-derive
   Phase 1's canonical pools for its 12 tokens and diff.
5. **M4 — read API (1 day).** `GET /v1/tokens/{mint}`, `/v1/launches`, `/v1/stats`, `/v1/search`,
   `/v1/cohort`, served from fixtures so the UI is never blocked. *Check:* contract tests; AC1.
6. **M5 — metric engine (1½ days).** `jobs/observe.py` + `engine/metrics.py` implementing §7 exactly,
   reusing Phase 1 formulas; statuses persisted. *Check:* AC4–AC8, AC13, AC14; replay Phase 1 coverage
   rows and assert equality.
7. **M6 — cohort engine (1 day).** `engine/cohorts.py`: cells, widening ladder, percentiles, 7d gate.
   *Check:* AC9–AC11 with a synthetic distribution whose percentiles are hand-computed.
8. **M7 — UI (1½ days).** Next.js App Router: landing, token page (7 sections), cohort view, launches
   view, coverage banner. Server components + `revalidate = 60`. *Check:* AC17; every tile renders a
   status, never a blank.
9. **M8 — deploy + soak (1 day).** Fly.io machine with volume, scheduled jobs in-process, `/healthz`,
   Vercel frontend, budget caps, runbook. *Check:* AC18; 24h soak with zero 5xx and a stable call rate.

Ship gate: M8 green **plus** AC1–AC18 passing. Anything not in §1.1 is not built.
