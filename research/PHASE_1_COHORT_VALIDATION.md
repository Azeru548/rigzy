# Phase 1 — Cohort Validation for Solana Token Launches (CoinGecko onchain)

**Project:** Rigzy — Solana token launch intelligence (Superteam × CoinGecko Long Tail hackathon)
**Question:** Can we construct reliable, deduplicated Solana token-launch cohorts from CoinGecko data?
**Evidence date:** 2026-12-07 · Analyst plan (`https://pro-api.coingecko.com/api/v3`) · network id `solana`
**Recommendation:** **PROCEED TO MVP** — with the scope limits in §8.

Phase 0 (`research/PHASE_0_DATA_FEASIBILITY.md`, `data/feasibility/`) is unchanged. This phase
reuses its verified endpoints and its exclusions, and adds 193 requests of new evidence
(`data/phase1/`).

| Tag | Meaning |
|---|---|
| `[VERIFIED]` | Directly observed in a response recorded under `data/phase1/` |
| `[DOCUMENTED]` | Stated in CoinGecko docs, not reproduced here |
| `[UNKNOWN]` | Not established by this work |
| `[BLOCKER]` | Prevents the feature as specified |

---

## 0. Executive summary

**The cohort unit works, but only if it is keyed on mint + launch pool, not on pools.**

| Finding | Evidence |
|---|---|
| Discovery yields 239 unique pools in 13 calls, of which **178 are launch candidates** | `candidates.csv`, `run_manifest.json` |
| Of 239 pools, **25 are major/quote pairs**, **31 are established markets >30d old** and **5 are duplicate pools** — counting pools as launches would inflate the launch count by **61/239 = 25.5%** | §3 table |
| **Deduplication is mandatory**: 12 mature mints held **159 pools** (avg 13.3, max 80) | `token_recall_summary.json` |
| Discovery alone sees ~1 pool per young token, so it **misses the launch pool for 3 of 12** mature mints (25%) | `token_recall_mature.csv` |
| Price change at 1h/6h is available for **100%** of eligible tokens, 24h for **94.4%**, 7d for **100%** of mature ones (n=3) | §5 |
| Volume decay and inactivity are computable from the same 2 calls per token | §5 |
| **Initial liquidity cannot be reconstructed** — `reserve_in_usd` is a current snapshot only | `[BLOCKER]`, §4 |
| A launch-day snapshot **cannot** produce 7d cohorts; it needs 8 days of accumulation, because backfilling by pool age costs ~22,600 calls per 8 days | §7 |

---

## 1. Method and sample size (tasks 1–3 setup)

`scripts/phase1_cohorts.py`, stdlib + `requests`, no database, no product code.

* Key read from `COINGECKO_API_KEY` only; never printed, never written to evidence. A scan of
  `data/phase1/` and the Phase 1 scripts for key material returns nothing; URLs in
  `requests.jsonl` go through the Phase 0 sanitizer.
* Discovery = union of `new_pools` (4 pages), `pools` (5 pages), `trending_pools` (2 pages) and
  `pools/megafilter?sort=pool_created_at_desc` (2 pages) → **13 calls, 260 rows, 239 unique pools**.
* Classification is structural and deterministic (§3). Coverage then measures the tokens that
  survive it.
* Coverage is not a random sample of launches: mature tokens are measured **first** (7d needs
  history), then the remainder is filled age-stratified (`stratified()`), so the denominators in
  §5 are honest per horizon.
* Rate limiting: 0.28s minimum interval. Measured throughput **0.5 req/s** — the binding
  constraint is per-request latency (~2s), not the documented 500 calls/min ceiling.

### Run totals `[VERIFIED]`

| Run | Requests | 200 | Non-200 | Wall clock |
|---|---|---|---|---|
| Aggregate (`phase1_cohorts.py`) | 148 | 148 | 0 | 295.8s |
| Token recall (`phase1_token_recall.py`) | 29 | 29 | 0 | ~150s |
| Endpoint probes (`phase1_probes.py`) | 16 | 16 | 0 | ~50s |
| **Total** | **193** | **193** | **0** | — |

No 429s, no retries, no failures. Every metric row in §5 therefore reflects data availability,
not throttling — which is the distinction the task asked for.

---

## 2. Reproduce

```bash
# key in an untracked .env (never in git, never in chat)
printf 'COINGECKO_API_KEY=%s\n' "$YOUR_KEY" > .env
set -a; . ./.env; set +a

# 1. endpoint probes (unknown endpoints, time-boxed)
python scripts/phase1_probes.py --out data/phase1/probes

# 2. discovery + classification + coverage
python scripts/phase1_cohorts.py --out data/phase1 \
  --pages-new 4 --pages-top 5 --pages-trending 2 --megafilter 2 \
  --expand 15 --coverage 60

# 3. mature token->pools recall probe (run after 2; reads coverage.csv)
python scripts/phase1_token_recall.py --out data/phase1 --limit 12 --min-age 1 --pages 4
```

---

## 3. Task 2 — discovery quality

239 unique pools, classified on structural rules only (no OHLCV needed):

| Category | Count | Rule |
|---|---|---|
| `candidate` (eligible launch) | **178** | non-major token, one canonical pool, pool age ≤ 30d |
| `major_asset_pair` | **25** | both legs are major/stable assets (`SOL / USDC` ×12, `WBTC / SOL` ×3, `USDT / USDC`, `cbBTC / WBTC`, …) |
| `other_exclusion` | **31** | pool older than 30d surfaced by top/trending lists — an established market, not a launch event |
| `duplicate_pool` | **5** | same mint, other pool (2 siblings within 24h, 3 later pools) |
| `insufficient_data` | **0** | no pool lacked both reserve and volume fields |
| **Total** | **239** | |

`[VERIFIED]`. **Exclusion rate = 61/239 = 25.5%.** Without the age rule, `$WIF`, `TRUMP`, `ZEC`,
`Fartcoin`, `PUMP` and `USELESS` would all have been counted as new launches in this snapshot —
they are 52 of the 239 pools and are old markets that `top_pools` surfaces by volume, not by
creation time.

### Age distribution `[VERIFIED]`

| | `<1d` | `1–3d` | `3–7d` | `7–30d` | `>30d` |
|---|---|---|---|---|---|
| all pools (239) | 164 | 12 | 8 | 3 | 52 |
| launch candidates (178) | 159 | 10 | 6 | 3 | 0 |

The practical consequence: **a daily discovery snapshot is overwhelmingly `<1d`**. Only 3
candidates in this snapshot were old enough to score at 7d.

### Discovery source behaviour `[VERIFIED]`

| Source | Pools contributed | Character |
|---|---|---|
| `top_pools` (5 pages) | 100 | volume-ranked → dominated by established markets (the source of all 31 age exclusions) |
| `new_pools` (4 pages) | 68 | genuinely fresh creations, but a **48h window** `[DOCUMENTED]` |
| `megafilter` (2 pages, sort=pool_created_at_desc) | 37 | fresh creations, overlaps `new_pools` heavily |
| `trending_pools` (2 pages) | 34 | momentum-ranked → mixes fresh and established |

**Do not assume a discovered pool is a launch.** That assumption is wrong for 25.5% of pools in
this dataset, and the two error modes (major pair, established market) are both cheap to detect
structurally.

### Copycat pressure `[VERIFIED]`

Within one snapshot, 12 *distinct mints* used the name `POPPY` at age 0.00d, plus `Poppy`,
`poppy`, `Satoshi`/`SATOSHI`. Symbol and name are **not** identities; only the mint is. Any cohort
key, display grouping or "is this the same token" check must use the mint address.

---

## 4. Task 1 — token resolution and canonical pool

### 4.1 Does `tokens/{mint}/pools` return enough pools? `[VERIFIED]`

12 mature mints, up to 4 pages each (29 calls, all `200`):

| Metric | Value |
|---|---|
| Pools found across 12 mints | **159** |
| Mints with >1 pool | **11 / 12** |
| Mean / median pools per mint | 13.25 / 2.5 |
| Max pools for one mint (`Jesus`, 3.4d old) | **80 (count is a floor — page cap hit)** |
| Mints whose returned count is a floor | 1 / 12 |
| Extra pools from `include_inactive_source=true` | **0 / 12** |

**Pagination undercount is real but bounded.** The endpoint caps at 20 rows/page; only the
80-pool token hit the cap within 4 pages. For the other 11, the count is exact. `include_inactive_source`
added nothing on this sample, so it is not needed for dedupe.

Critically, **discovery sees far fewer pools than exist**: the 15-mint expansion sample found only
20 pools total across those mints (avg 1.3), versus 13.3 for mature mints. A young token has 1–5
pools; a busy one has dozens within days. Dedupe cannot be skipped and cannot rely on discovery
alone.

### 4.2 Base vs quote, and major assets `[VERIFIED]`

`relationships.base_token` / `quote_token` give both legs directly, so the *launched* token is
resolvable without heuristics:

* both legs major → major pair, exclude;
* base major, quote not → launched token is the **quote** leg (direction=`quote`);
* otherwise → launched token is the **base** leg.

Majors are detected by a known-mint table **plus** known major/stable symbols **plus** a
quote-frequency rule (a mint appearing as the quote leg in ≥3 discovered pools). Recognised: 16
mints. This matters: the Phase 0 sample already contained a `TOKEN/WBTC` pool, and this run
contains `LAURA / WBTC`, `LAURA / SOL`, `SOL / USD1`, `cbBTC / WBTC`, `cbBTC / USDC`. Pool
*position* is not a signal — of the 178 launch candidates, **172 are quoted in SOL**, 4 in WBTC,
1 in USDC and 1 in a pump.fun mint; the quote leg varies while the base leg is the launch.

Symbol matching must be case-insensitive: `sol / SOL` appeared as a pool name and would otherwise
slip through as a launch.

### 4.3 Avoiding "many pools = many launches" — dedupe result `[VERIFIED]`

Within the discovery window, 5 of 209 mints had >1 pool:

| Mint | Pools | Kind | DEXes |
|---|---|---|---|
| `Cockroach` | 2 | sibling within 24h | meteora-damm-v2 + meteora-dbc |
| `BITCOINER` | 2 | sibling within 24h | meteora-damm-v2 + meteora-dbc |
| `STRK` | 2 | later pool (59d after launch) | meteora + raydium-clmm |
| `ZEC` | 2 | later pool | orca |
| `STONK` | 2 | later pool (20d apart) | meteora + orca |

So one launch can produce a **launch-day sibling** (same token, second venue) and **late expansion
pools**. Both are the same launch and must not be counted twice. The classification rule is in
§4.4; the measured effect of *not* deduping the 15-mint sample was 1 extra "launch" for a token
whose real launch pool was older (the correction applied in `run_manifest.launch_pool_corrections`).

### 4.4 Canonical pool rule (deterministic, implemented in `classify()`)

```
pools(mint)        = union of pools seen in discovery and in tokens/{mint}/pools pages
launch_pool(mint)  = argmin pool_created_at over pools(mint)
                     tie-break 1: highest volume_usd.h24   (the busier venue is the real one)
                     tie-break 2: lexicographically smallest pool address (stability)
launch_ts(mint)    = pool_created_at(launch_pool)

sibling pool   : created within 24h of launch_ts        -> same launch, not a new event
later pool     : created > 24h after launch_ts          -> expansion pool for an existing token
```

`[VERIFIED]` that this recovers the earlier pool in the 3/12 cases where discovery had a later one
(`Blip`, `MINT`, `FEPE`), i.e. **discovery alone understates launch age for 25% of mature tokens**.

**Canonical pool does not discard history.** All pools are retained; the canonical pool supplies
the launch-relative series, and later pools contribute to token-level volume/price when the token
series is used (§6.4). This is the answer to "choose a canonical pool without discarding useful
market history": canonicalise the *timestamp*, aggregate the *market*.

---

## 5. Task 3 — historical cohort coverage

60 tokens measured, **2 calls each** (one hourly window `launch_ts … min(launch_ts+8d, now)` and
one daily window), `include_empty_intervals=true`, `token=<launch mint>` so the series is the
*launched token's* price rather than the pool's base leg. `[VERIFIED]`

Sample: `<1d` 41 · `1–3d` 10 · `3–7d` 6 · `7–30d` 3 → 19 tokens old enough for 24h+.

| Metric | Computed | Eligible denominator | Coverage | Other statuses |
|---|---|---|---|---|
| 1h price change | 19 | 19 | **100%** | 41 `NOT_YET_ELAPSED` |
| 6h price change | 19 | 19 | **100%** | 41 `NOT_YET_ELAPSED` |
| 24h price change | 17 | 18 | **94.4%** | 1 `GAP`, 42 `NOT_YET_ELAPSED` |
| 7d price change | 3 | 3 | **100%** | 57 `NOT_YET_ELAPSED` |
| Volume decay (day+7 / day+1) | 3 | 3 | **100%** | 57 `NOT_YET_ELAPSED` |
| Inactivity in first 24h | 19 | 19 | **100%** | 41 `INSUFFICIENT_WINDOW` |

`[VERIFIED]`. Creation timestamp was present for **60/60 (100%)** measured tokens and for
**239/239** discovered pools.

### Failure reasons, named `[VERIFIED]`

* The single 24h `GAP` (`GEP`, 1.33d old) had 22 hourly buckets where 25 were expected — the
  horizon bucket is genuinely absent from a series that otherwise exists. Not a zero, not a rate
  limit.
* 41 young tokens are `NOT_YET_ELAPSED`, not failures: the horizon plus one closed bucket had not
  passed. (An earlier version counted the current *incomplete* hour as a `GAP`; that was fixed —
  it was understating coverage by ~8 points.)
* 41 tokens are `INSUFFICIENT_WINDOW` for inactivity (<12 hourly buckets): a token 40 minutes old
  has a trivially perfect inactivity score, so the metric is suppressed rather than reported.
* **No `UNAVAILABLE` rows occurred** — all series requests succeeded. `data_state` was
  `OBSERVED_ACTIVITY` for 60/60; no token in this sample had a fully flat first day (§9, bias 1).

### Value shape (why definitions matter) `[VERIFIED]`

| Metric | n | Median | Min | Max |
|---|---|---|---|---|
| 1h price change | 19 | +714.1% | −42.8% | +884,975.8% |
| 6h price change | 19 | +1,176.7% | −41.1% | +908,853.6% |
| 24h price change | 17 | +818.1% | +91.9% | +2,363,516.2% |
| 7d price change | 3 | +1,516.6% | +332.7% | +4,036.2% |
| Volume decay | 3 | 0.12 | 0.09 | 1.27 |
| Inactivity 24h | 19 | 0.000 | 0.000 | 0.533 |

The `+884,975.8%` outlier is not a bug: the entry is the first hourly **open**, and a pool that
opens at a near-zero price makes the ratio explode. Any cohort statistic must use medians or log
returns and must guard the entry denominator (§6.1). Inactivity median 0.000 with 11/19 exactly
zero reflects the discovery bias in §9: these pools were surfaced *because* they were active.

---

## 6. Task 5 — metric definitions (exact)

`T` = `launch_ts` (from the canonical pool), `B(x)` = the UTC hour bucket containing `x`.
All series are fetched with `include_empty_intervals=true` so a flat hour is an explicit zero
rather than a hole.

### 6.1 Price change

```
entry        = open( first hourly candle with ts >= B(T) )        # the launch bucket
P(dt)        = close( candle covering T + dt )                    # dt ∈ {1h, 6h, 24h, 7d}
price_change(dt) = (P(dt) / entry) - 1
```

Data requirement: one hourly series covering `T … T+8d` (one request), `token=<launch mint>`.
Guards:
`entry is None` → `UNAVAILABLE`; `entry <= 0` or `entry < 1e-8` → `UNDEFINED_PRICE_BASIS`
(today this is the 884,975% case — it is a legitimate observation, not a valid *ratio*);
`now < T + dt + 1h` → `NOT_YET_ELAPSED`; series exists but the horizon candle is absent → `GAP`;
request failed or empty series → `UNAVAILABLE`.

Known imprecision: the launch bucket is partial (a token created at :59 has 1 minute in its first
bucket), so 1h returns are measured from bucket open, not from the first trade.

### 6.2 Volume decay

```
day(k)      = floor(T / 86400) + k
V(k)        = sum(volume of daily candles whose day == day(k))
volume_decay = V(7) / V(1)
```

Data requirement: one daily series covering `T … T+9d`. Guards: `V(1) == 0` →
`NOT_COMPUTABLE_NO_DAY1_VOLUME` (a zero ratio is undefined, not infinite); `V(1)` or `V(7)` absent
→ `GAP`; age `< 8d` → `NOT_YET_ELAPSED`. `day(0)` is the partial launch day and is **recorded
separately** (`volume_day0_partial_usd`), never used in the ratio — it is not comparable across
launch times of day.

### 6.3 Observed inactivity

```
buckets      = hourly candles with B(T) <= ts < min(T + 24h, now)
inactivity   = |{b in buckets : volume(b) == 0}| / |buckets|
```

Data requirement: the same hourly series as §6.1. Guards: `|buckets| < 12` →
`INSUFFICIENT_WINDOW`; `< 90%` of expected buckets present → `GAP`.

### 6.4 The three states the task asked to separate

| State | Meaning | How it is detected |
|---|---|---|
| **No recorded activity** | We have the data and there were no trades. | Series present, every bucket `volume == 0` → `data_state=OBSERVED_NO_ACTIVITY`, metric = 1.0 / `NOT_COMPUTABLE_NO_DAY1_VOLUME` |
| **Missing historical data** | The window exists but the bucket is absent from the response. | Series present, horizon bucket missing → `GAP` (1 case in 60) |
| **Unavailable API coverage** | The request failed or returned nothing. | `UNAVAILABLE` / `data_state=UNAVAILABLE_COVERAGE` (0 cases in 60) |
| *Not yet elapsed* | Nothing is missing; time has not passed. | `NOT_YET_ELAPSED` (41 of 60 at 24h) |

These four are never collapsed into `0`. That is the core of "do not count failures as zeros".

---

## 7. Task 6 — unknown-endpoint probes (16 calls, time-boxed)

`data/phase1/probes/`, all `200`, zero errors.

### 7.1 Minute / second OHLCV — `[VERIFIED]`, **not adopted**

| Granularity | Candles/page | Time span/page | Reaches creation? |
|---|---|---|---|
| `minute` agg 1 | 1000 | 16.7h | yes, but ~9 pages for a 6-day pool |
| `minute` agg 5 | 1000 | 83.3h | yes (2 pages covered creation) |
| `second` agg 1 | 1000 | **0.42h (25 min)** | only at ~57 pages/day |

Available and contiguous, but launch-window access is paged at 16.7h/page (minute) or 25 min/page
(second). **Decision: use hourly buckets.** Minute resolution buys nothing for 1h/6h/24h/7d
horizons and costs 9–57× the calls. Second data is only relevant for sub-minute sniper analysis,
which is out of scope.

### 7.2 Token-wide OHLCV and trades — `[VERIFIED]`, **adopted for price**

| Endpoint | Result |
|---|---|
| `tokens/{mint}/ohlcv/hour` | `200`, 192 candles for an 8-day window on a 438-day-old token, earliest = creation day |
| `tokens/{mint}/ohlcv/day` | `200`, 11 candles, earliest = creation day |
| `tokens/{mint}/trades` | `200`, 300 rows, cursor present, rows carry `pool_address` + `pool_dex` |
| `tokens/{mint}/trades/range` | `200`, 300 rows, cursor, 6.2h per page for a busy pool |

This is the useful discovery of the phase: **one token-wide call replaces N per-pool calls** for a
token with 80 pools, and the series starts at the token's creation.

What is *not* verified: that the token-wide series is numerically identical to the canonical pool's
series (it may span pools and liquidity states) → `[UNKNOWN]`. Numeric equivalence must be checked
on ~20 tokens before the aggregate is trusted for scoring.

Token-wide trades are **still newest-first at 300 rows/page**: `trades/range` delivered 6.2h per
page on a busy pool, so launch-day buy/sell counts remain expensive exactly as Phase 0 measured.

### 7.3 `pools/megafilter` — `[VERIFIED]` works, **not viable for age backfill**

* `200`, 20 rows/page, sortable by `pool_created_at_desc`, filterable by `reserve_in_usd_min` etc.
* A filtered query (`sort=h24_volume_usd_desc`, `reserve_in_usd_min=50000`) returned pools created
  in **2024-11**, so it can reach old markets.
* **But paging is chronological and fine-grained**: page 1 oldest `14:56:48`, page 3 oldest
  `14:55:47` — 40 pools spanned **61 seconds** of creations (~0.66 pools/s).

Extrapolated cost to reach a given age: ~57,000 pools/day of creations ⇒ **~2,850 pages per day of
history**, so an 8-day backfill (to score 7d for today's cohort) is **~22,600 calls** and ~12 hours
at the measured 0.5 req/s. Even `new_pools`' 48h window is ~5,700 pages. **Decision: accumulate
snapshots daily; do not backfill by age.**

---

## 8. Task 4 — the cohort definition

Deterministic, and implementable from the columns in `candidates.csv` + `coverage.csv`.

### 8.1 Unit

```
launch_event := (token_mint, launch_pool, launch_ts)
```
One row per **mint**, never per pool. `launch_pool`/`launch_ts` from §4.4. Sibling pools within
24h and later pools are attached to the same event as market context, never as new events.

### 8.2 Eligibility filter (all must hold)

1. Both legs are **not** major/stable (§4.2), else exclude as `major_asset_pair`.
2. `launch_ts` is the earliest pool creation known for the mint (after `tokens/{mint}/pools`
   expansion), else the pool is a later pool and the *token* is not a new launch.
3. `launch_ts` falls inside the cohort window being built (UTC day/week).
4. The canonical pool returns an hourly series (else `UNAVAILABLE`, excluded from the cohort and
   counted, not zero-filled).
5. Pool age ≤ 30d **for the "new launch" cohort**; older mints are backfill/control only.

### 8.3 Matching criteria (what a cohort is matched *on*)

| Criterion | Status | Definition |
|---|---|---|
| Token age at observation | **IN** | hours since `launch_ts`; horizons 1h/6h/24h/7d |
| Launch period | **IN** | UTC day of `launch_ts` (day is the cohort grain; week for rollups) |
| DEX / pool type | **IN** | `dex` of the canonical pool (`pumpswap`, `raydium`, `raydium-clmm`, `meteora`, `meteora-dbc`, `meteora-damm-v2`, `orca`, `byreal`, `pancakeswap-v3-solana`, `manifest`) |
| Quote asset class | **IN** | `SOL` / stable / other, from the quote leg |
| Availability of historical observations | **IN, as a filter and a reported field** | tokens whose horizons are `GAP`/`UNAVAILABLE` are excluded from the scored cohort and reported as coverage loss |
| **Initial liquidity** | **REMOVED** | `[BLOCKER]` — see §8.4 |

### 8.4 Why initial liquidity is removed (explicit)

`reserve_in_usd` is a **point-in-time** field on the pool object; there is no historical reserve
series (`Pois/USDC` probe in Phase 0 confirmed day OHLCV reaches creation while no reserve history
exists), and `liquidity_events` returns `400 "Liquidity events are not tracked for this network or
DEX."` for byreal, raydium-clmm and raydium `[VERIFIED in Phase 0]`. Net-add events are also not an
absolute reserve, so they cannot be converted into one.

**Therefore initial liquidity is not a matching criterion, and current `reserve_in_usd` is never
used as a substitute.** Current reserve may only appear as a *descriptive* column, and any
liquidity-based bucket is out of scope until a historical reserve source exists.

Proxy that *is* defensible if needed later: `day(0)` volume (`volume_day0_partial_usd`) — a
launch-day activity level, explicitly not liquidity. `[DOCUMENTED]` limitation: it is a flow, not
a stock, and is partial-day.

---

## 9. Known biases

1. **Visibility/survivorship bias in discovery (largest).** All four discovery endpoints are
   activity- or momentum-ranked. 60/60 measured tokens showed `OBSERVED_ACTIVITY`; **no
   dead-on-arrival launch entered the sample**, so the base rate of zero-activity launches is
   `[UNKNOWN]` and inactivity statistics from this channel are optimistic (median 0.000, 11/19
   exactly zero).
2. **Launch-bucket truncation.** Entry price is the first hourly **open**, not the first trade, so
   1h returns are biased by up to an hour of early price action — and the first bucket is partial
   by construction.
3. **Ratio instability at near-zero entry.** Median +714% and a +884,975% outlier show the metric
   is heavy-tailed by construction. Cohort statistics must be median/log-based, and the entry
   denominator must be guarded (`UNDEFINED_PRICE_BASIS`).
4. **Copycat/name collision.** 12 distinct mints named `POPPY` in one snapshot. Symbol/name
   grouping is unsafe; key on mint.
5. **Pagination floor.** One of 12 mints hit the 80-pool floor; its true pool count is `[UNKNOWN]`.
   For dedupe this only affects which pools are attached, not `launch_ts` (which is the *earliest*,
   and earlier pools are on page 1 under the default sort).
6. **Discovery understates launch age for ~25% of mature tokens** (3/12) — mitigated by the
   expansion call, which is mandatory for any token that reaches the scored cohort.
7. **`new_pools` 48h window** `[DOCUMENTED]`: any day the collector misses cannot be recovered
   cheaply (§7.3).
8. **Established-token exclusion is a 30-day heuristic.** A genuinely new launch that somehow
   appears only after 30 days would be dropped. No such case was observed, but the threshold is a
   choice, not a measurement.

---

## 10. API request costs (measured, `[VERIFIED]`)

| Operation | Calls | Notes |
|---|---|---|
| Discovery snapshot | **13** | 239 pools; scales with pages, not with pools |
| Classification | **0** | structural, from discovery payload only |
| Canonical pool resolution (per mint) | **1–4** | 20/page; 1 page covers 11/12 mature mints; 4 pages still floored at 80 pools |
| Coverage (per token, all horizons) | **2** | hourly 8d window + daily 9d window, `include_empty_intervals=true` |
| Endpoint probes | 16 | one-off |

**Per-launch cost ≈ 3–6 calls** (1–4 resolution + 2 series). At ~0.5 req/s measured that is
~6–12s per launch. For 500 launches/day: ~1,500–3,000 calls/day, ~45k–90k/month; if the documented
500k credits/month maps 1:1 to calls that is 9–18% `[UNKNOWN — credit-per-call rate not verified]`.

Optimisation available and verified: **token-wide** `ohlcv/hour` replaces the per-pool series with
one call per token regardless of pool count (§7.2) — but numeric equivalence to the canonical pool
is `[UNKNOWN]`.

---

## 11. Remaining blockers

| # | Blocker | Impact | Workaround in scope now |
|---|---|---|---|
| 1 | **No historical liquidity/reserve series** | initial-liquidity matching, liquidity retention | removed from cohort (§8.4); describe only |
| 2 | **7d cohorts need 8 days of accumulation** | a launch-day demo cannot show 7d at scale (n=3 here) | ship 1h/6h/24h; accumulate daily and backfill 7d lazily as cohorts mature |
| 3 | **Age backfill via megafilter is ~22,600 calls per 8 days** | cannot reconstruct past 7d cohorts on demand | never backfill by age; snapshot daily |
| 4 | **Trade-level buy/sell at launch is expensive** (newest-first, 300/page, 6.2h/page) | buy/sell imbalance, trade-count retention | keep out of MVP (Phase 0 already reduced scope) |
| 5 | **Token-wide vs canonical-pool series equivalence** `[UNKNOWN]` | whether the 1-call optimisation changes values | per-pool series for scored cohorts until checked |
| 6 | **Dead-on-arrival base rate unknown** (selection bias) | cohort base rates are optimistic | never report absolute failure rates; report within-channel shares |

---

## 12. Recommendation

**PROCEED TO MVP.**

The cohort *unit* is now grounded: mint-keyed launch events with a deterministic canonical pool, a
measured 25.5% structural exclusion rate, verified dedupe (13.3 pools/mint average, 80 maximum),
and 94–100% coverage for 1h/6h/24h and 100% for the small mature 7d sample. The three things that
are *not* available (historical reserve, cheap age backfill, cheap launch-day trade counts) are
each excluded explicitly rather than approximated.

Build with exactly this scope:

* **Discovery:** daily snapshot via `new_pools` + `megafilter`; `top_pools` only as a control,
  always filtered by the 30d rule.
* **Identity:** mint-keyed; expand via `tokens/{mint}/pools`; canonical pool per §4.4.
* **Metrics:** 1h/6h/24h price change, volume decay, inactivity — with the four statuses in §6.4
  stored alongside every value. 7d only for cohorts that have aged 8 days.
* **Cohorts:** UTC launch-day grain, matched on age, DEX, quote class and availability; **no
  liquidity criterion**.
* **Explicitly out:** buy/sell imbalance, trade-count retention, liquidity retention, minute/second
  data, any backfill by pool age.

Keep Phase 0 evidence and conclusions untouched; everything above is additive and reproducible
with `scripts/phase1_*.py` into `data/phase1/`.
