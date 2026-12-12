# Rigzy — P4 Historical Outcome Benchmarking Audit

**Date:** 2026-12-12
**Scope:** read-only. Numbers below come from a read-only query against the copy
`var/soak/p2_measure.db` (schema v4). The real soak database was not opened for writing.
**Question:** can Rigzy compare a launch with historical launches at the same stage, using the
metrics it already stores?

---

## 0. Short answer

**Yes, and it needs no new table.** The `metric` table already holds one row per token, metric and
horizon, with a status and a value that is non-null only when `status='COMPUTED'`. The cohort
engine already contains the ladder, the percentile rule and the sample gate. P4 adds a read-time
benchmark per metric and exposes it on the token API.

The limit is **sample size**, not code. In the measured database no metric reaches 20 comparable
peers in its exact-day cell. The server must therefore say "not enough comparable launches", not
show a percentile built from two tokens.

## 1. What the stored data supports today

Measured on the v4 copy (191 tokens, 26 launch days, 6 DEXes):

| Metric | Window | COMPUTED | GAP | INSUFFICIENT_WINDOW | NOT_YET_ELAPSED | UNAVAILABLE / other |
|---|---|---|---|---|---|---|
| `price_change` 1h | 1h | **40** | 15 | – | 76 | 1 |
| `price_change` 6h | 6h | **16** | 39 | – | 76 | 1 |
| `price_change` 24h | 24h | **11** | 38 | – | 82 | 1 |
| `price_change` 7d | 7d | **0** | 1 | – | 130 | 1 |
| `max_drawdown` | 7d | **0** | 131 | – | – | – |
| `time_to_peak` | 7d | **0** | 131 | – | – | – |
| `intraday_range` | 24h | **11** | 119 | – | – | 1 `UNDEFINED_BASIS` |
| `volatility` | 24h | **11** | 120 | – | – | – |
| `inactivity_24h` | 24h | **16** | 40 | 76 | – | – |
| `volume_decay` | day+1…7 | **0** | 2 | – | 130 | – |

Read this table as a description of the **evidence that exists**, not of the code. Every benchmark
P4 adds is ready; four of them (7d price, drawdown, time to peak, volume decay) have no computed
subject in this dataset, so they correctly show `UNAVAILABLE` until the observation job fills them.

The forward flow tables from P2 do not help P4: they cover 182 tokens but only one observation
period each in this copy, so they cannot form a distribution. They stay out of P4.

## 2. Which launches can be peers

A peer is eligible only when all of these hold:

1. `token.state <> 'EXCLUDED'`;
2. `token.identity_confidence IN ('HIGH','MEDIUM')` — the rule the cohort job already applies;
3. the token has a canonical pool, and that pool supplies the DEX and quote class;
4. its row for the **same metric and same horizon** is `COMPUTED` with a non-null value.

Conditions 1–3 define the pool of candidates. Condition 4 decides who enters the distribution.
Rows with `GAP`, `UNAVAILABLE`, `NOT_YET_ELAPSED`, `INSUFFICIENT_WINDOW` or
`UNDEFINED_BASIS` are counted per status in `excluded_by_status` and never imputed.

## 3. How cohorts are formed

P4 reuses the Phase 2 ladder unchanged, but evaluates it **per metric**:

```
EXACT      same launch day, same DEX, same quote class
DROP_DEX   same launch day, any DEX, same quote class
DROP_QUOTE same launch day, any DEX, any quote class
WEEK       same UTC Monday–Sunday week, any DEX, any quote class
MONTH      same calendar month, any DEX, any quote class
```

The first rung with at least **20 COMPUTED peers** is used. The rung that was used is reported as
`level`, with its `window_start` and `window_end`, so a month-wide comparison can never be read as
an exact-day one.

**Stage compatibility** is structural, not a label:

* every benchmark entry fixes one `metric` **and** one `horizon`, so a 24h range is never compared
  with a 7d drawdown;
* a peer enters only when its own metric for that same window is `COMPUTED`, which means the peer
  has already lived through the whole window;
* launch stage comes from the ladder's launch window, exactly as for the existing price bench.

Age buckets are **not** an extra key. Bucket edges would split a valid single-day cohort, and the
horizon already encodes how much time has elapsed.

## 4. Self-exclusion

`cohorts.peers()` filters `mint != subject_mint` before any count is taken. P4 calls it for every
rung, so the subject never enters `n_peers`, `n_computed`, the quartiles or its own percentile.
A test asserts that a subject alone in its cell gets zero peers and `INSUFFICIENT_SAMPLE`.

## 5. Minimum sample and coverage

| Rule | Value |
|---|---|
| Minimum COMPUTED peers for a percentile and quartiles | **20** (`MIN_PERCENTILE_PEERS`) |
| 7d price additionally stops "accumulating" at | 20 (`MIN_7D_PEERS`) |
| Median at 10 peers | **not published by P4**; P4 publishes a distribution only at 20 |
| No peers at all | `INSUFFICIENT_SAMPLE`, counts still shown |
| Subject metric absent or not computed | `UNAVAILABLE`, no distribution, no zero |
| Peer coverage | `n_computed / n_peers`, `null` when no peers matched, plus `excluded_by_status` |

Below the threshold the API returns the counts and the reason. It returns no percentile, no
median, no quartiles — a missing comparison is never a zero and never an estimate.

## 6. Percentile and quartiles

Same formulas as the existing cohort engine, so a P4 number and an M6 snapshot cannot disagree:

* percentile = `(less + 0.5 × equal) / n`, over the COMPUTED peer values only;
* quartiles by Hyndman–Fan type 7 linear interpolation;
* `p50` is the median.

Ranking is ascending for every metric. "Lower than 70%" is a position in the distribution; it is
not a quality judgement.

## 7. What cannot be measured yet

* **7d price change**: 0 computed subjects. Peers exist only in principle until tokens reach 7d.
* **Maximum drawdown and time to peak**: 0 computed in this dataset; the P1 metrics are `GAP` for
  every token because the stored hourly history is shorter than the window.
* **Volume decay**: 0 computed; day+7 has not elapsed for the stored launches.
* **Anything token-wide and historical**: reserve history starts at P2 collection; it cannot rank
  launches that predate it.
* **Liquidity and holders**: not stored, and outside the entitlement. P4 does not use them.
* **Predictive statements**: a percentile is a description of the past. P4 makes no forecast and
  no score.

## 8. Recommendation

1. Add `backend/engine/outcomes.py`: 8 benchmark definitions over the existing metrics, each using
   `cohorts.ladder`, `choose_rung`, `evaluate`, `peers` and the 20-peer gate.
2. Add one read query per metric to `backend/db/repo.py`; no schema change, no migration, no job.
3. Add an `outcomes` block to `GET /api/tokens/{mint}`. No new endpoint.
4. Add a "Historical benchmarking" section to the token page that states the peer counts, the
   cohort level and the window, and says in plain language that this is descriptive.

This reuses every stored row, makes no request, and keeps the subject out of its own cohort.
