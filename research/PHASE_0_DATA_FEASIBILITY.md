# Phase 0 — CoinGecko Onchain Data Feasibility for Solana Launch Cohorts

**Project:** Rigzy — Solana token launch intelligence (Superteam × CoinGecko Long Tail hackathon)
**Question:** Does CoinGecko's onchain (GeckoTerminal) data, on **Analyst plan** access, support reliable token-launch performance cohorts?
**Date of evidence:** 2026-12-07
**Verdict:** **PROCEED WITH REDUCED SCOPE** — see §8.

Evidence tiers used throughout:

| Tag | Meaning |
|---|---|
| `[VERIFIED]` | Directly observed in an API response recorded in `data/feasibility/` |
| `[DOCUMENTED]` | Stated in official CoinGecko docs, not independently reproduced |
| `[UNKNOWN]` | Not established by this spike |
| `[BLOCKER]` | Prevents a reliable metric/feature as specified |

Everything below is reproducible from `scripts/coingecko_spike.py` and `scripts/history_probe.py`. No metric in this report was inferred from documentation alone; where the API disagreed with the docs, the discrepancy is called out.

---

## 0. Executive summary

**What works.** Pool discovery, pool metadata, `pool_created_at`, hour/day OHLCV back to a pool's first trade, and rolling volume/transaction windows are all solid on Solana. 112 requests, 109 `200`, in 248 seconds, no throttling at Analyst limits.

**What does not.**
1. **There is no historical liquidity/reserve series.** `reserve_in_usd` is a *point-in-time* field only. Liquidity retention (§6.4) cannot be computed honestly and must be dropped.
2. **`trades/range` returns newest-first** and only 300 records per page. Reaching launch trades on a busy pool costs **hundreds of calls per pool** (measured: 900 trades covered an 11-minute slice of a 0.5-day-old pool). Launch-window buy/sell and trade-count retention are therefore *expensive*, not impossible.
3. **`liquidity_events` is partially unavailable**: it returns HTTP 400 `"Liquidity events are not tracked for this network or DEX."` for byreal, raydium-clmm and a raydium pool, and is documented as starting May 2026 only.

**What is therefore in scope for the hackathon build:** price change at 1h/6h/24h/7d, volume decay, active-hour share, and pool inactivity — all from OHLCV, ~4 calls per pool. That is a defensible, honest product.

---

## 1. Endpoint map (task 1)

Base URL (paid): `https://pro-api.coingecko.com/api/v3/onchain`
Auth header: `x-cg-pro-api-key: $COINGECKO_API_KEY` (hackathon Analyst key verified with `GET /ping` → `200 {"gecko_says":"(V3) To the Moon!"}`)
Solana network identifier: **`solana`** — `[VERIFIED]` present in `GET /onchain/networks?page=1`.

| Purpose | Endpoint | Key params | Plan gate | Status |
|---|---|---|---|---|
| List networks (get `solana` id) | `GET /networks` | `page` | all paid | `[VERIFIED]` 200 |
| **Discover new pools** | `GET /networks/solana/new_pools` | `page`, `include` | all paid; pages >10 need Analyst | `[VERIFIED]` 200, 20/page, **48h window only** `[DOCUMENTED]` |
| Discover/older pools | `GET /networks/solana/pools` | `page`, `include` | all paid | `[VERIFIED]` 200, 20/page |
| Discover/trending | `GET /networks/solana/trending_pools` | `page` | all paid | `[VERIFIED]` 200 |
| Filter pools by creation/age | `GET /pools/megafilter` | `networks`, `sort=pool_created_at_desc`, `reserve_in_usd_min`, … | **Analyst+** | `[DOCUMENTED]` — not exercised |
| Search by mint/name/symbol | `GET /search/pools` | `query` | all paid | `[DOCUMENTED]` |
| **Token mint → pools** | `GET /networks/solana/tokens/{token_address}/pools` | `page`, `sort`, `include_inactive_source` | all paid | `[VERIFIED]` 200 |
| **Pool metadata** | `GET /networks/solana/pools/{address}` | `include=base_token,quote_token,dex` | all paid | `[VERIFIED]` 200 |
| Pool + token info (GT score, holders, launchpad) | `GET /networks/solana/pools/{address}/info` | — | all paid | `[VERIFIED]` 200 — **`data` is a JSON array** here, not an object |
| Token metadata | `GET /networks/solana/tokens/{address}/info` | — | all paid | `[VERIFIED]` 200 — `data` is an object |
| **Historical OHLCV** | `GET /networks/solana/pools/{pool}/ohlcv/{timeframe}` | `timeframe=day\|hour\|minute\|second`, `aggregate`, `limit<=1000`, `before_timestamp`, `currency=usd`, `token=base`, `include_empty_intervals` | all paid; minute/second granularity effectively paid | `[VERIFIED]` 200 |
| **Recent trades** | `GET /networks/solana/pools/{pool}/trades` | `trading_period=1d\|7d\|30d`, `cursor`, `per_page<=300`, `trade_volume_in_usd_greater_than`, `include_anomalous` | `trading_period`/`cursor`/`per_page` need Analyst+; without them: last 300 trades / 24h `[DOCUMENTED]` | `[VERIFIED]` 200, cursor-truncated |
| **Trades in a time range** | `GET /networks/solana/pools/{pool}/trades/range` | `from`, `to` (required, ≤30d), `per_page<=300`, `cursor` | **Analyst+** | `[VERIFIED]` 200 |
| **Liquidity events** | `GET /networks/solana/pools/{pool}/liquidity_events` | `kind=add\|remove`, `volume_in_usd_greater_than`, `per_page<=50`, `cursor` | **Analyst+**, history **from May 2026** `[DOCUMENTED]` | `[VERIFIED]` 200 **and** 400 (see §6.4) |
| Token-wide trades (all pools) | `GET /networks/solana/tokens/{token}/trades[/range]` | as pool trades | Analyst+ | `[DOCUMENTED]` |

### Response fields that matter for cohorts

Pool object (`/pools/{addr}`) — `[VERIFIED]`, from `data/feasibility/analyst/raw/sample_pool_detail.json`:

```json
{
  "id": "solana_bFFhKc4dHsiBBzgC4NkGWoWvmTQBJkq2NXTFS73PAHN",
  "type": "pool",
  "attributes": {
    "address": "bFFhKc4dHsiBBzgC4NkGWoWvmTQBJkq2NXTFS73PAHN",
    "name": "LAURA / SOL",
    "pool_created_at": "2026-12-07T00:45:46Z",
    "base_token_price_usd": "...", "quote_token_price_usd": "...",
    "fdv_usd": "...", "market_cap_usd": null,
    "reserve_in_usd": "158139.0588",
    "volume_usd": {"m5": "...", "h1": "...", "h6": "...", "h24": "2994050.31281038"},
    "transactions": {"h24": {"buys": 5113, "sells": 4201, "buyers": 2100, "sellers": 1900, "unique_traders": 3900}},
    "price_change_percentage": {"m5": "...", "h1": "...", "h6": "...", "h24": "..."},
    "launchpad_details": {"graduation_percentage": 100, "completed": true,
                          "migrated_destination_pool_address": "..."},
    "pool_fee_percentage": null, "locked_liquidity_percentage": null
  }
}
```

OHLCV response — `data.attributes.ohlcv_list` is an array of `[timestamp, open, high, low, close, volume]`, newest-first. `[VERIFIED]`
Trade record — `block_number, tx_hash, tx_from_address, from/to_token_amount, price_from/to_in_usd, block_timestamp, kind ("buy"|"sell"), volume_in_usd, is_anomalous`. `[VERIFIED]`
Liquidity event — `kind ("add"|"remove"), block_timestamp, base/quote_token_amount, *_price_in_usd, volume_in_usd`. `[VERIFIED]`

**`pool_created_at` is the anchor for every cohort metric** and it is present on every pool observed (12/12), identical between the list response and the detail response. `[VERIFIED]`

---

## 2. Experiment design (task 2)

`scripts/coingecko_spike.py` — isolated, stdlib + `requests`, no DB, no product code.

* Key read from `COINGECKO_API_KEY`; never printed, never written; URLs are passed through a sanitizer that strips `x_cg_pro_api_key`/`api_key` before recording. A secret scan over `data/` and `scripts/` for the key returns nothing.
* Two backends: `--backend coingecko` (keyed, `--tier pro|demo`) and `--backend public` (keyless `api.geckoterminal.com/api/v2`, same data source, no Analyst fields). The keyless run is retained in `data/feasibility/public_keyless/` as a *contrast* for plan depth.
* Discovery = union of `new_pools` (2 pages), top `pools` (3 pages), `trending_pools` (1 page) → **116 unique pools in 6 calls**.
* Selection is stratified into 5 age buckets, preferring pools with ≥$5k reserve and ≥$1k 24h volume so the metrics can actually be exercised and recorded.
* Per pool: detail → daily OHLCV → hourly OHLCV → trades → `trades/range` → `liquidity_events` → token→pools. Every request is logged to `requests.jsonl` with path, params, status, latency, item count and error body.
* Rate limiting: min-interval throttle (Analyst default 0.3s ≈ 200/min, vs the documented 500/min ceiling) plus `429` retry with `Retry-After`.

### Reproduce

```bash
# 1. key in an untracked .env (never in git, never in chat)
printf 'COINGECKO_API_KEY=%s\n' "$YOUR_KEY" > .env        # or set it in the shell
set -a; . ./.env; set +a

# 2. aggregate sweep (Analyst, 12 pools, 5 age buckets)
python scripts/coingecko_spike.py --backend coingecko --tier pro --analyst \
  --pools 12 --pages-new 2 --pages-top 3 \
  --max-daily-pages 2 --max-hourly-pages 2 --max-trade-pages 3 \
  --token-pools-limit 4 --min-interval 0.3 \
  --out data/feasibility/analyst

# 3. targeted history probe (depth, empty intervals, trade ordering)
python scripts/history_probe.py --out data/feasibility/analyst --hourly-page-cap 25

# 4. keyless control run (no key needed; 6-month history)
python scripts/coingecko_spike.py --backend public --pools 12 --min-interval 2.2 \
  --out data/feasibility/public_keyless

# guard: refuses to run keyed mode without a key
python scripts/coingecko_spike.py --backend coingecko --pools 3   # exits 2
```

### Run receipt (this report's primary dataset)

```
requests_made: 112   status: {200: 109, 400: 3}   duration: 248.0s
discovery: 6 calls -> 116 pools; sampled 12
age buckets: <1d 3 | 1-3d 3 | 3-7d 3 | 7-30d 1 | >30d 2
400s: 3 x liquidity_events ("Liquidity events are not tracked for this network or DEX.")
```

The keyless control run recorded 13×429 at a 2.05s interval, confirming the public mirror's ~30/min ceiling and that 429-counting requests are cheap to detect.

---

## 3. Sampled pools (`data/feasibility/analyst/pool_sample.csv`)

| Pool address | Name | DEX | Age (d) | created_at | reserve USD | vol 24h USD |
|---|---|---|---|---|---|---|
| `bFFhKc4dHsiBBzgC4NkGWoWvmTQBJkq2NXTFS73PAHN` | LAURA / SOL | pumpswap | 0.565 | 2026-12-07T00:45:46Z | 158,139 | 2,994,050 |
| `GjEKrkpqLEyWAH8spViksbdXsQBJA3tBsihwih4MEbNn` | BITCOINER / WBTC | pumpswap | 0.553 | 2026-12-07T01:03:45Z | 53,281 | 4,000,175 |
| `GuQsbRtgjucbFG21wyvHMAC9zTPSdPJsHS96XoLHt2Rt` | LAURA / WBTC | pumpswap | 0.772 | 2026-12-06T19:47:11Z | 12,916 | 3,046,849 |
| `2SsqUyn6b56CVFYPuntD7Yjz9XMZVVjEq6CFySjof46c` | Blip / WBTC | pumpswap | 1.078 | 2026-12-06T12:26:44Z | 57,765 | 2,499,357 |
| `A3BXHzvtY6KguMWPDSAtSMckEietRnGPBGYKYdbqt98f` | MINT / SOL | raydium | 1.141 | 2026-12-06T10:56:45Z | 25,791 | 545,648 |
| `AU5Guv7nrmGnhM2kfJu8xNeag4ETgj8jUGGfke9ZhBzJ` | ACR / SOL | pumpswap | 1.755 | 2026-12-05T20:12:37Z | 204,831 | 135,472 |
| `DNbigxWkHfPoV3e2VXgdAFD1vNHu1tkhNB7qBxYAUFgc` | FUNNY / SOL | pumpswap | 5.985 | 2026-12-01T14:40:19Z | 33,765 | 49,569 |
| `BJ95wP5e4RmLJVcGd1KCG2L8k4tsSCQuik9DhBTGaGwv` | ABR / SOL | pumpswap | 6.492 | 2026-12-01T02:31:01Z | 162,183 | 8,932 |
| `4RLTAZp37cxrx1Lj5fo1gZn6vWf9PoS8CWVMMBbJBubR` | NAUGHTY / SOL | pumpswap | 6.616 | 2026-11-30T23:32:03Z | 22,964 | 11,410 |
| `FnHWfV49ywCtGCDTyf34AVN8BiXxcgXUKqLctkrkP1gQ` | JIMMY / SOL | pumpswap | 13.714 | 2026-11-23T21:11:11Z | 32,401 | 81,076 |
| `23XoPQqGw9WMsLoqTu8HMzJLD6RnXsufbKyWPLJywsCT` | USDT / USDC | byreal | 220.595 | 2026-05-01T00:02:19Z | 1,083,117 | 13,841,733 |
| `8sLbNZoA1cfnvMJLPfp98ZLAnFSYCFApfJKMbiXNLwxj` | SOL / USDC 0.01% | raydium-clmm | 220.597 | 2026-05-01T00:00:02Z | 281,788 | 129,871 |

**Discovery does not filter for "launched tokens".** `new_pools`/`pools` gave 2 of 12 pools whose base asset is a major (USDT/USDC, SOL/USDC). In those pools `base_token_address` is `So111…112`/`Es9v…NYB`, **not** a launched mint. Any cohort builder must (a) resolve which side of the pool is the new token, and (b) exclude pairs where both sides are blue chips. `[VERIFIED]`

---

## 4. Historical coverage (task 3)

### 4.1 Can we retrieve from the pool's earliest trading activity? — **Yes, with paging** `[VERIFIED]`

For every sampled pool younger than 30 days, OHLCV reaches the pool's first candle in one call, and the first candle's bucket *starts before* `pool_created_at` because candles are aligned to the interval:

| Pool age | daily candles | first candle vs creation | hourly candles | first candle vs creation |
|---|---|---|---|---|
| 0.565 d | 1 | −0.032 d | 15 | −0.03 h |
| 6.492 d | 7 | −0.105 d | 138 | −0.03 h |
| 13.714 d | 15 | −0.883 d | 330 | +0.02 h |
| 220.595 d | 183 | **+38.0 d** | 2000 (page cap) | — |

The 220-day pools look "truncated at ~6 months", **but that is a per-call window, not a data floor.** Asking explicitly with `before_timestamp` returned real candles at the pool's birth `[VERIFIED]`:

```
pool 3qCiZdvg… (created 2025-09-25T05:26:21Z, 438 d old)
  GET ohlcv/day?before_timestamp=1759382781 -> 200, 8 candles, 2025-09-25 .. 2025-10-02
  GET ohlcv/hour?before_timestamp=1758864381 -> 200, 25 candles, 2025-09-25T05:00 .. 2025-09-26T05:00
  GET ohlcv/day?before_timestamp=1758864381 -> 200, 2 candles, 2025-09-25 .. 2025-09-26
```

**Trap this spike originally fell into:** a short page (`len(candles) < limit`) is *not* proof that history is exhausted. `coingecko_spike.py` now records `stop_reason` (`creation_reached` / `short_page` / `page_cap` / `request_failed`) so this is never silently mislabelled again — and the first (buggy) interpretation was corrected, not papered over.

Plan depth `[VERIFIED]` by contrast: the keyless mirror returned exactly 183 daily candles starting 2026-06-08 for a 753-day-old pool (a 6-month cap), while Analyst returned candles from 2025-09-25 (≈14 months) for the 438-day pool. This matches the docs: Basic = 6 months, Analyst+ = Sept 2021 onward.

### 4.2 Can we identify pool creation timestamp? — **Yes** `[VERIFIED]`

`pool_created_at` is present on 12/12 pools, consistent between list and detail, ISO-8601 UTC, second precision. It is the correct cohort `t0`.

### 4.3 Are early liquidity and volume observations recoverable? — **Volume yes, liquidity no** `[VERIFIED]`

* Early **volume**: yes, day-0/1 candles exist and are partial-day (e.g. JIMMY day-0 $1,434,629 — a partial day; day+1 $2,886,528; day+7 $259,357).
* Early **liquidity**: no. `reserve_in_usd` is only a current snapshot; there is no reserve/liquidity history in any OHLCV endpoint, and `liquidity_events` is partial (§6.4). `[BLOCKER]` for liquidity retention.

### 4.4 Can trade history be paginated without missing records? — **Paginates, but newest-first and costly** `[VERIFIED]`

* `/trades` (Analyst, `trading_period=7d`, `per_page=300`): 300 rows, `meta.next_cursor` non-null on **12/12 pools** → the default call never returns a pool's full recent history.
* `/trades/range` (`from`/`to` in UNIX seconds): 900 records in 3 pages for each pool, `next_cursor` still non-null. Ordering is **newest-first**: for the 0.565-day-old LAURA/SOL pool, 900 trades covered only `14:06:42Z → 14:17:47Z` — an **11-minute slice** of a 24-hour-old pool.
* Extrapolated: ~81 trades/min ⇒ ~117k trades on day 1 ⇒ **~390 pages (≈390 calls) for one pool's launch day.**
* Format gotcha `[VERIFIED]`: `from=2026-12-06T19:47:11Z` → `400 "Invalid from. must be a UNIX timestamp in seconds, or an ISO date/datetime (YYYY-MM-DD or YYYY-MM-DDTHH:MM)"`. A trailing `Z` is rejected; `YYYY-MM-DDTHH:MM` or epoch seconds are accepted. The client now sends epoch seconds.
* Window limit `[DOCUMENTED]`: `from`/`to` required, ≤30 days, both inclusive, neither in the future.

So: pagination is complete *in principle* (cursor until `null`), but "without missing records" is only true if you pay for every page, and you must page **from the newest record backwards** to reach launch.

### 4.5 Can multiple pools for one token be found and deduplicated? — **Yes, with a recall caveat** `[VERIFIED]`

`GET /networks/solana/tokens/{mint}/pools` returned real multi-pool sets:

| Base token (mint) | Pools returned |
|---|---|
| `38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump` (JIMMY) | 20 (page cap, likely undercount) |
| `DYHe8XLXtdDoFHYp5zxjjqqthkN85esNettvdeSgKQhy` (MINT) | 5 |
| `HaPNBJRytrx27CxZAppiFPbP5JAHzSXHAXfiHKhhpump` (LAURA) | 2 |
| `4qsoLNAv7EwPSuGMaMqU76wyVT5Be4h7Sg2AMdF7pump` (ABR) | 2 |

20 per page with paging beyond 10 pages needing Analyst+; a 20-row result is the page cap, not proof of exactly 20 pools. `launchpad_details.migrated_destination_pool_address` is exposed and is the intended signal for pump.fun-style migration, so bond-curve pool → AMM pool can be chained rather than double-counted. `[VERIFIED]` (field present) / `[UNKNOWN]` (how reliably migration is populated at scale).

### 4.6 Meaningful gaps or inconsistencies — **Yes, three** `[VERIFIED]`

1. **Skipped empty intervals by default.** `ohlcv` omits intervals without swaps, so a missing candle is ambiguous: no trades, or not recorded. Consequence in this run: 2 backfilled pools got `price_change_1h = GAP`. Mitigation exists (`include_empty_intervals=true`) but see next point.
2. **`include_empty_intervals=true` narrows the window.** On the 438-day pool, the filled response returned 183 daily candles covering only 2026-06-08→now (135 zero-volume), while the default response returned 183 candles spanning **2025-10-23→now**. Mechanism `[UNKNOWN]`; the operational rule is: filling gaps requires explicit `before_timestamp` chunking (as the docs' "max 6-month range per call" implies).
3. **`liquidity_events` is not universally supported** — see §6.4.
4. **Pool age vs first candle**: the 220-day pools' first daily candle is **38 days after creation**, and the 438-day pool's default daily series starts **28 days after creation**. Whether that is dormancy or missing early data is `[UNKNOWN]`; it must be flagged per pool rather than assumed to be zero activity.

---

## 5. Metric feasibility (task 4)

Counts are from `data/feasibility/analyst/metrics_feasibility.csv` (12 pools). Statuses are the script's own verdicts, not assertions.

| Metric | Computed | Other statuses | Verdict |
|---|---|---|---|
| Price change 1h | 10 | 2 GAP | **GO** |
| Price change 6h | 9 | 3 GAP | **GO** |
| Price change 24h | 7 | 2 GAP, 3 not elapsed | **GO** |
| Price change 7d | 1 | 2 GAP, 9 not elapsed | **GO (needs D+7 maturity)** |
| Volume retention (day+7 / day+1) | 1 | 5 not comparable, 4 not elapsed, 2 GAP | **CONDITIONAL** |
| Trading-activity retention | 0 | 12 GAP | **NO — redefine** |
| Liquidity retention | 0 | 2 PARTIAL, 10 unavailable | **NO — `[BLOCKER]`** |
| Buy/sell at launch | 0 | 12 tail-slice only | **NO for cohort-wide; sample only** |
| Pool inactivity | 12 | — | **GO** |

### 5.1 Price change 1h / 6h / 24h — **computable** `[VERIFIED]`

Entry = `open` of the first hourly candle at/after `pool_created_at`; target = `close` of the candle covering `t0+h`. Real outputs:

```
+77.91%   entry 0.002076602 (2026-12-07T01:00Z) -> t0+1h 0.003694544
-32.01%   entry 2.442189e-05 (2026-12-06T11:00Z) -> t0+1h 1.660542e-05
+293.13%  entry 8.627147e-05 -> t0+1h 3.391580e-04
+0.00%    entry 6.570765e-05 -> t0+1h 6.570765e-05   (flat hour, no trades)
```

Caveats to encode, not hide: a `GAP` means "no candle in that hour", and a `0.00%` can mean either genuinely flat or no trades — the two must be distinguished with `include_empty_intervals` before any cohort average is published. Partial-day day-0 volume also makes "1h" fuzzy for pools whose first candle bucket begins 30-50 minutes before creation.

### 5.2 Price change 7d — **computable, but only on mature pools** `[VERIFIED]`

9/12 sampled pools were younger than 7 days at collection time, so 7d is structurally unavailable for a same-day cohort. A 7d cohort needs the cohort to be ≥8 days old before scoring; this is a product scheduling constraint, not a data defect. Verified example: JIMMY entry `8.627147e-05` → t0+7d `5.274485e-04` = **+511.4%**.

### 5.3 Volume retention/decay — **conditional** `[VERIFIED]`

Computed `day+7 / day+1` on daily candles works when day+1 volume > 0: JIMMY = **0.0899** (day+1 $2,886,528 → day+7 $259,357, day-0 partial $1,434,629). But 5/12 pools had **day+1 volume of zero**, making the ratio undefined — typical for dead-on-arrival launches. Honest handling: report raw day+1/day+7/day+30 volumes plus a bucketed decay class, or use `log1p` ratios with an explicit zero bucket. A plain mean ratio across a cohort is misleading.

### 5.4 Trading-activity retention — **not computable as specified** `[VERIFIED]`

`transactions.buys/sells/buyers/sellers` only exist for **rolling windows relative to now** (`m5…h24`) — there is no historical transaction-count series. Historical activity must come from trades, which requires full newest-first pagination (§4.4) and hit `GAP` on all 12 pools in this run because the 3-page cap only reached the tail.

**Redefinition that is cheap and honest:** *active-hour share* — fraction of hourly candles with volume > 0 over the pool's life (needs `include_empty_intervals` chunking). It measures the same "did activity survive" concept from OHLCV alone, ~1-3 calls per pool. Recommended replacement.

### 5.5 Liquidity retention — **`[BLOCKER]`** `[VERIFIED]`

No reserve/liquidity history exists in any endpoint used. `liquidity_events`:

* `200` with events for some pools: JIMMY pool → 2 events (1 add, 1 remove, volume_in_usd per event); another pool → 2 events.
* `400 "Liquidity events are not tracked for this network or DEX."` for byreal, raydium-clmm, and one raydium pool (3 of 12).
* `[DOCUMENTED]` history only from **May 2026**, so pre-May launches have no liquidity event record at all.

Even where events exist, they yield a *net flow*, not an absolute reserve at `t0`, so a **retention ratio cannot be computed**. Anything resembling "liquidity retention" would be fabricated. Drop the metric; keep `reserve_in_usd` as a *current* snapshot only.

### 5.6 Buy/sell activity — **tail-slice only unless you pay** `[VERIFIED]`

12/12 pools produced `COMPUTED_TAIL_SLICE`, e.g. LAURA/SOL `buys=543, sells=357` over `14:06:42→14:17:47` (11 minutes), JIMMY `buys=517, sells=383`. Because the endpoint is newest-first, a page-capped slice is **not** a launch-window measure; labelling it as one would be a false claim. Launch-window buy/sell requires the ~390-call day-1 backfill per busy pool.

### 5.7 Pool inactivity — **computable** `[VERIFIED]`

From hourly candle density: `pool_inactivity = empty_intervals / expected_intervals`. All 12 computed (e.g. `0.121` = 19/157 flat hours for ABR/SOL; `0.0` for the 14-hour-old pool). With `include_empty_intervals` this is exact; without it, missing candles are treated as empty, which conflates "no trades" with "not recorded" — acceptable only if the metric is explicitly named *observed inactivity*.

---

## 6. Limitations (task 5)

### 6.1 Missing historical data
* No historical reserve/liquidity series — `[BLOCKER]` for liquidity metrics. `[VERIFIED]`
* `liquidity_events` history starts May 2026 and is DEX-dependent. `[DOCUMENTED]` + `[VERIFIED]` (400s).
* OHLCV depth is plan-gated: Basic 6 months, Analyst Sept 2021 → verified Analyst reached ≥14 months. `[DOCUMENTED]`/`[VERIFIED]`
* Early-day holes in old pools (28-38 days after creation) of unknown cause. `[UNKNOWN]`

### 6.2 API plan restrictions
* `trades/range`, `liquidity_events`, `pools/megafilter`, token-wide trades, holders/top_traders, `new_pools` pagination beyond page 10 → **Analyst+**. The hackathon key is Analyst until 2026-12-31; after that, the product's data layer stops working unless a paid plan is bought. **This is a hard, dated dependency.**
* Demo/keyless access truncates history to ~6 months and caps at ~30 calls/min. `[VERIFIED]`

### 6.3 Rate limits and request costs
* Analyst: **500 calls/min, 500k credits/month**, overage $0.0005/call. Every request counts toward the minute limit regardless of status. `[DOCUMENTED]`
* Measured per-pool cost of this sweep: **~8.5 calls/pool** (detail + daily + hourly + trades + range + liquidity + token pools). A 500-pool cohort ≈ 4,000-5,000 calls — under 1% of the monthly allowance.
* **Launch-day trade backfill dominates**: ~390 pages for one hot pool-day. 500 such pools ≈ 195k calls — ~39% of the monthly budget, and hours of wall-clock. This is the cost cliff that decides scope.
* `429` handling is mandatory: the keyless control run logged 13×429 at 2.05s spacing.

### 6.4 Pool migration / multi-pool complications
* One token can have 2-20 pools (§4.5); 20 is a page cap. Aggregating volume/price across pools changes the metric definition and must be decided explicitly (per-pool vs token-level).
* `launchpad_details.migrated_destination_pool_address` exists but its reliability at scale is `[UNKNOWN]`; without it, bond-curve and post-migration AMM pools double-count.
* `base_token_address` is not necessarily the launched token (2/12 pools were majors) — cohort membership must be derived from token metadata/launchpad signals, not from position in the pool name. `[VERIFIED]`

### 6.5 Metrics that cannot be computed honestly
* **Liquidity retention** — no reserve history; `liquidity_events` partial and net-flow only. `[BLOCKER]`
* **Launch-window buy/sell and trade-count retention at cohort scale** — computable but at ~390 calls/pool-day; not "reliable" within hackathon constraints.
* **"First N minutes" price action** — `minute` timeframe exists `[DOCUMENTED]` but was not exercised here; minute-level launch behaviour remains `[UNKNOWN]` and, on this evidence, 1h is the safe granularity.
* **Cross-DEX token-level price** — the token-wide OHLCV/trades endpoints are Analyst+ and were not exercised; per-pool only is `[VERIFIED]`.

---

## 7. Data integrity notes (how the numbers were kept honest)

* The first keyless run mislabelled 429-throttled OHLCV calls as "pool has no candles" (`NOT_COMPUTABLE: 5`). Fixed: a failed request now sets `request_failed` and is reported separately from `empty_response`; the aggregate `NOT_COMPUTABLE` count for 1h fell from 5 to 1 once real Analyst data replaced throttled data.
* The first interpretation of a "short page" as "reached creation" was wrong (§4.1) and is now recorded as an explicit `stop_reason`.
* `buy_sell_ratio` was initially labelled `COMPUTED` even though the slice covered only the newest minutes; it is now `COMPUTED_TAIL_SLICE` with the exact slice timestamps in the note.
* Zero metrics, zero synthetic fills: every row in `metrics_feasibility.csv` is COMPUTED, GAP, NOT_YET_ELAPSED, NOT_COMPUTABLE*, PARTIAL or ROLLING_ONLY.

---

## 8. Recommendation

> ## **PROCEED WITH REDUCED SCOPE**

Not *REJECT*: the core of a launch-intelligence product — creation time, launch price, 1h/6h/24h/7d performance, volume decay, activity and inactivity — is computable from real, deep, cheap OHLCV data on Solana, at roughly 4 calls per pool.

Not *PROCEED* as originally scoped: **liquidity retention cannot be built at all**, and **launch-window buy/sell + trade-count retention** cost ~390 calls per busy pool-day, which is neither cheap nor fast enough to claim "reliable cohorts" in a hackathon build.

### In scope (ship this)

| Feature | Source | Cost/pool |
|---|---|---|
| Pool discovery + age bucketing | `new_pools` (48h) + `pools` + `trending_pools` + `pool_created_at` | ~0.05 |
| Launch snapshot (price, FDV, launchpad details, GT score, holders) | `pools/{addr}` + `pools/{addr}/info` | 2 |
| Price change 1h / 6h / 24h | `ohlcv/hour` from launch | 1-2 |
| Price change 7d, volume decay (day+1 / day+7) | `ohlcv/day` from launch | 1 |
| Activity: **active-hour share** (redefined, §5.4) | `ohlcv/hour` + `include_empty_intervals` | +0-1 |
| Inactivity (observed flat-hour share) | same candles | 0 |
| Token→pool grouping / dedupe | `tokens/{mint}/pools` + `launchpad_details` | 1 |

### Out of scope (do not build, or label as unsupported)

* Liquidity retention and any "TVL at launch" claim — **no data**.
* Cohort-wide launch-window buy/sell split and trade-count retention — attach only to a small sampled set, clearly marked "sampled", or omit.
* Cross-pool/cross-DEX token aggregates — needs token-wide endpoints; `[UNKNOWN]`, unexercised.
* Anything requiring `liquidity_events` as a primary input (DEX-dependent 400s, May-2026 floor).

### Conditions / next decisions

1. **Plan dependency is dated:** the Analyst key expires 2026-12-31. Building a data layer that silently dies on 2027-01-01 must be a conscious choice, with a paid Analyst fallback budgeted.
2. **Define the cohort unit before coding:** per-pool or per-token (dedupe via `tokens/{mint}/pools`). The two are not interchangeable and per-token is the more defensible product claim.
3. **Maturity rule:** a 7d cohort is only scoreable 8 days after the pool's `pool_created_at`. Product copy must not imply live 7d numbers.
4. **Two open experiments worth 30 minutes before the build:** (a) `minute` OHLCV at launch (does it survive `aggregate=5` for new pools?), (b) token-wide `tokens/{mint}/ohlcv` for cross-pool price. Both are Analyst+ and unexercised here — do not claim them until probed.

---

## Appendix A — Artifacts

```
scripts/coingecko_spike.py        aggregate sweep (keyed + keyless backends, ledger, metrics)
scripts/history_probe.py          targeted depth/empty-interval/trade-ordering probe
research/PHASE_0_DATA_FEASIBILITY.md
data/feasibility/analyst/
  pool_sample.csv                 12 pools: address, dex, created_at, reserve, volume, launchpad
  coverage.csv                    43 columns: candle counts, first-candle gaps, stop_reason, trade slices
  metrics_feasibility.csv         per-pool x per-metric status/value/note (the evidence table)
  ohlcv_daily.csv                 extracted daily candles for all sampled pools
  ohlcv_hourly.csv                extracted hourly candles for all sampled pools
  trades_sample.csv               sanitized trade rows (tx_hash truncated)
  token_pool_map.csv              mint -> pools with creation time, reserve, volume
  requests.jsonl                  every request: path, params, status, ms, items (no key)
  run_manifest.json               args, status counts, errors, metric summary
  probe_<pool>.json               depth tests incl. include_empty_intervals comparison
  probe_summary.json
  raw/sample_*.json               sanitized sample responses (new_pools, pool detail, ohlcv, trades,
                                  pool_info, token_info)
data/feasibility/public_keyless/  keyless control run (6-month history, 13x429) for plan contrast
```

Sanitization: no API key in any file (scanned); `tx_hash` truncated in CSV samples; `requests.jsonl` records the URL with credential params stripped. `.env` is git-ignored and holds the key; nothing reads it except the shell export.

## Appendix B — Commands actually executed

```
python scripts/coingecko_spike.py --backend public --pools 12 --min-interval 2.05 \
  --out data/feasibility/public_keyless
python scripts/coingecko_spike.py --backend coingecko --tier pro --analyst --pools 12 \
  --pages-new 2 --pages-top 3 --max-daily-pages 2 --max-hourly-pages 2 \
  --max-trade-pages 3 --token-pools-limit 4 --min-interval 0.3 \
  --out data/feasibility/analyst
python scripts/history_probe.py --out data/feasibility/analyst --hourly-page-cap 25
```

Manual verification requests (recorded in this report, not scripted): `GET /ping`; `before_timestamp` depth queries on `3qCiZdvg…`, `23XoPQqGw9…`, `8sLbNZoA1c…`; `trades/range` with an ISO-`Z` `from` (expected 400); `pools/{addr}/info` and `tokens/{addr}/info`.
