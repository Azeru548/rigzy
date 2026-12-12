# Rigzy — P3 Cross-Pool Analytics Audit

**Date:** 2026-12-12
**Scope:** read-only audit of stored data and read path. No request was made and the real soak
database was not modified.
**Question:** can Rigzy measure a token's activity across *all* its known pools, using only data it
already has?

---

## 1. What the data model already provides

| Fact | Table | Key | P3 use |
|---|---|---|---|
| Token identity | `token` | `mint` | groups every pool under one mint |
| Launch pool | `token.canonical_pool` | pool address | the canonical/comparison side |
| Pool → token | `pool.mint`, `pool.relation`, `pool.dex` | `address` | grouping, labelling, DEX |
| Rolling flow | `pool_flow_snapshot` | `(pool_address, observed_ts, window)` | volume, buys, sells per pool |
| Reserve | `pool_reserve` | `(pool_address, observed_ts)` | already shown per pool by P2 |
| Price series | `candle` (`series_scope='token'`) | `(subject, timeframe, bucket_ts)` | already token-wide; no change |

`pool` already stores every pool resolution found, with `relation` in
`canonical | sibling | expansion | unknown | excluded`. A token's pools are therefore one join away:
`pool.mint = token.mint`.

`pool_flow_snapshot` is written per pool from feed bodies the pipeline already fetches. It carries
the same six rolling windows (`m5 … h24`) for every pool, each with its own `observed_ts`. That is
exactly the shape a cross-pool sum needs: **same window, same observation instant, different pools**.

## 2. Can it be aggregated?

**Yes, for forward-collected flow only.** Three properties make it work:

1. **One grouping key.** `pool.mint` resolves every pool to the mint. No symbol, no name, no
   address guessing.
2. **One row per pool per window per observation.** The P2 natural key already prevents duplicates,
   so a sum over pools cannot double-count a pool.
3. **Windows are labelled and never mixed.** `window` is a column, so an `h24` total is built only
   from `h24` rows.

What it **cannot** do, and must not claim:

* **No history before collection.** `pool_flow_snapshot` starts when P2 collection started. A
  cross-pool series has no value before the first stored observation.
* **No coverage for unobserved pools.** A pool that never appeared in a feed body has no flow row.
  A sum over observed pools is not the token's total. The block therefore reports
  `pools_observed` next to `pools_total` and sets `complete = false` when they differ.
* **No exact simultaneity.** Each feed body has its own `fetched_at`; pages of one discovery run are
  seconds apart. Summing rows with different `observed_ts` would mix periods. P3 buckets
  observations into **15-minute periods** (`floor(observed_ts / 900) * 900`) and takes **one row per
  pool per period** (the newest). A pool seen twice inside one period counts once.
* **No reserve aggregation meaning.** Summing reserves across pools is possible but says little and
  P2 already reports reserve per pool. P3 does not sum it.
* **Excluded pools.** A pool with `relation='excluded'` is still stored and may still carry flow
  rows. P3 includes every pool that has an observation and shows `relation`, so a reader can see an
  excluded pool's contribution instead of silently dropping it.

## 3. Duplicate-counting risks and how they are closed

| Risk | Closure |
|---|---|
| Same pool counted twice in one period (two runs) | `ROW_NUMBER()` keeps the newest row per `(window, pool, period)` |
| Same response replayed | already prevented by the P2 natural key |
| Windows added together (`m5 + h1 + h24`) | totals are always computed **within one window** |
| Canonical pool counted twice | canonical is a *view* of one pool's contribution, not an extra row |
| Missing value read as zero | a NULL stays NULL; a total that skipped a pool is labelled partial |
| Symbol collision joining tokens | only `pool.mint` is used |

## 4. Limitations to expose

1. `pools_total` is every pool row for the mint, including `unknown` and `excluded`.
2. `pools_observed` is pools with at least one flow row in **any** period.
3. `complete` is true only when every pool of the mint contributed a row to that period.
4. `observed_at` is the newest `observed_ts` inside the period; the period start is also returned.
5. `partial` on a window means at least one observed pool had no volume or no buy/sell counters.
6. At most the newest **six periods per window** are read, so the API cost is bounded.
7. Buy share is a ratio of sums, not a mean of shares.

## 5. Recommendation

Implement cross-pool aggregation **at read time**, with no new table and no new migration:

* one new SQL statement in `backend/db/repo.py` (join, 15-minute period, per-pool dedupe, newest six
  periods);
* one pure aggregation module, `backend/engine/cross_pool.py`, so the arithmetic is testable
  without a database;
* one response block, `cross_pool`, on `GET /api/tokens/{mint}` (no new endpoint);
* one frontend section.

Read-time aggregation is preferred over a stored rollup because the source rows are already
indexed by pool, a token has few pools, and a stored rollup would be a second truth that can drift
from P2 data. The query is bounded to six periods and the token's own pools.

**No new API call, endpoint, RPC, table or migration is needed.**
