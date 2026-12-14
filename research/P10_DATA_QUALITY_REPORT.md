# P10 — Data Quality and Ingestion Accuracy

Date: 2026-12-12. Scope: audit, fix and verify. No ingestion run, no provider request, no change
to the live database, no budget increase, no new analytics, no deployment.

All investigations ran on a copy of the live database (`var/soak/p10_copy.db`, made with the
`sqlite3` backup API) and on the pre-P9 backup (`var/soak/p10_pre_p9.db`). The live database was
only ever opened read-only.

---

## 1. Series-mismatch flags (26 tokens)

### 1.1 What the data showed

* 26 tokens carry `token_flag(flag='series_mismatch')`.
* The hourly buckets on both sides are already hour-aligned (every `bucket_ts % 3600 = 0`, both
  scopes), so timestamp alignment was **not** the cause.
* The pool series is short, not shifted: the overlap between the token series and the pool series
  is 1–2 buckets, while the token series covers 2–186 buckets.
* 160 of the 257 canonical pools have exactly one hourly bucket, and 44 have two. This is ordinary
  provider behaviour: a launch pool often stops trading minutes to hours after the token launch,
  or the canonical pool was created later than the token.
* Stored OHLCV bodies match the candle rows they produced, so no parsing or write error is
  involved. Missing buckets are already handled as `GAP`, never as zero.
* All 26 flagged tokens had **no** price metric at all: 14 of them had `price_change:1h = GAP`
  even though the token series was complete.

### 1.2 Root cause

The §7.6 rule says: when the token and pool series differ by more than 1%, the pool series becomes
the price source and the confidence drops one level. That rule is right about *disagreement* and
wrong about *usability*. A pool that traded for two hours and then stopped covers 1–2 buckets of a
token series that may run for days. Switching to it turns every price metric into `GAP` on the
evidence of one or two candles.

### 1.3 Fix

`backend/engine/metrics.py`:

* `series_mismatch` now returns `(exceeded, delta, bucket, compared, token_buckets)`.
* New `pool_price_source(exceeded=, compared=, token_buckets=)`: the pool becomes the price source
  only when it overlaps at least `MISMATCH_MIN_OVERLAP = 6` closed buckets **and** at least
  `MISMATCH_POOL_COVERAGE = 0.5` of the token's closed buckets.

`backend/jobs/observe.py` and `backend/jobs/recompute.py` use that function. The flag is still
written, the confidence still drops one level, and the flag text now states the coverage and the
source used, e.g. "the pool series covers only 2 of 46 hourly buckets, so price metrics stay on the
token series unless it cannot compute".

`backend/jobs/observe.py` also adds a per-metric fallback (`price_metric`): a price metric that
comes out `GAP` on the chosen series is retried on the other series and, when that one computes,
it is used for that metric, with its own `series_scope` and `retrieved_at`. Only `GAP` falls back —
an `UNAVAILABLE` from a failed request is never hidden by the other series.

Warnings were not suppressed: the token stays flagged, the confidence stays reduced, and the flag
detail is more explicit than before.

### 1.4 Effect on the data (measured on the copy)

| | before | after |
|---|---|---|
| flagged tokens | 26 | 26 |
| tokens whose price source is the pool | 26 | 0 |
| metric rows changed | – | 136 |
| `GAP` → `COMPUTED` | – | 136 |
| `COMPUTED` → `GAP` | – | **0** |
| `COMPUTED` → other status | – | 0 |

The 136 rows are the price metrics of the 26 tokens (1h/6h/24h/7d plus intraday range, volatility,
max drawdown, time to peak) that had no value while the token series in fact had one. Three tokens
(`CpzLbjh77N`, `GVzhPxhxLN`, `HHUW3cWCeK`) would have lost a value under the coverage rule alone;
the per-metric fallback keeps it from the pool series. No existing metric regresses.

---

## 2. Truncated mint `4it4auVMDWy5Bf4VhvYPhfV4LERvei5sTmyeKm5fj1Ru`

### 2.1 What the data showed

* 131 pools are stored for this mint, in 8 pages (pages 1–8), i.e. 160 rows fetched (some rows
  repeat across pages).
* The pool list was not stuck in a loop. `resolve` is limited to 4 pages per run by design, so
  page 5 onward is simply the next run's work: run P7 read pages 1–4, run P9 read pages 5–8, and
  the next run reads from page 9. This is expected, bounded behaviour, not truncation.

### 2.2 Real defects found and fixed

1. The flag text always claimed "read pages 1-N" from page 1, which is false for any run that
   started at page 5. It now reads `read pages {start_page}-{last_page}`.
2. No guard against the provider returning the same page twice: that would have burned the page
   budget on duplicate rows and could have looped. A repeated page is now detected
   (`pool_page_repeated`), ends the list without a page-cap penalty, and is reported in the flag
   detail.

Current flag for this mint: `next_page=9; read pages 1-8, the pool count is a floor`.

---

## 3. Request estimator

### 3.1 Root cause

The resolve term of the estimate was a fixed number of pages per mint (`resolve_subjects` × a
constant). In practice a mint is paged until its list ends, and a busy mint needs more than one
run, so the estimate was low: 763 calls against 798 actual (P9).

### 3.2 Fix

`backend/jobs/estimate.py`: new `resolve_pages_per_mint()` reads the measured pages per mint from
the `ingest_run` history, and the resolve term adds `expected new mints × measured pages per mint`.
The `resolve_subjects` count and the note are updated so the report explains the term.

### 3.3 Result

| input | estimate | actual | error |
|---|---|---|---|
| pre-P9 copy | 803 (discover 5, resolve 60, observe 738) | 798 (5/55/738) | +0.6% |
| current copy (296 tokens) | 948 (discover 5, resolve 55, observe 888) | – | – |

The old estimate for the same input was 763 (−4.4%).

---

## 4. Data integrity (copy of the live database)

| check | result |
|---|---|
| duplicate flow / reserve / candle rows | 0 |
| misaligned hourly buckets | 0 |
| future or negative bucket timestamps | 0 |
| zero or negative open/close | 0 |
| negative volume | 0 |
| orphan rows (metric, candle, pool) | 0 |
| `scripts/phase2_validate_schema.py` invariants | 0 failures (`ALL DDL AND INVARIANTS OK`) |
| `COMPUTED` rows with a NULL value | 0 |
| non-`COMPUTED` rows with a value | 0 |
| canonical pool chosen after an earlier eligible pool | 0 (7 apparent cases were equal-timestamp ties) |

Notes:

* 2 stale `token.category = 'duplicate_pool'` labels (`8nLYWB1q…`/`DfSgsP9S…`,
  `9PjVeywZ…`/`DigUmC14…`) remain in the live database. Label only; no metric or pool row is wrong.
* 4 pool relation/category label mismatches, cosmetic, no numeric effect.
* The single `COMPUTED` `price_change` equal to 0 is real: that token's open equals its close.

---

## 5. Changes

| file | change |
|---|---|
| `backend/engine/metrics.py` | coverage constants, 5-tuple `series_mismatch`, `pool_price_source` |
| `backend/jobs/observe.py` | coverage rule, per-metric `GAP` fallback, per-metric scope/retrieved, flag detail |
| `backend/jobs/recompute.py` | coverage rule, 5-tuple unpack |
| `backend/jobs/resolve.py` | repeated-page guard, correct page range in the flag |
| `backend/jobs/estimate.py` | resolve term from measured pages per mint |
| `backend/jobs/discover.py` | `_reconcile` follows `token.canonical_pool` when set |
| `backend/tests/*` | P10 tests for each change (see below) |

Tests added or updated: `test_metrics.py` (5-tuple, coverage boundary), `test_observe.py`
(short pool keeps the token source, missing token bucket falls back for that metric only),
`test_resolve.py` (repeated page ends the list before the page cap), `test_p8_estimate.py`
(resolve term counts expected mints), `test_discovery.py` (canonical pool keeps its label).

## 6. Checks

| check | result |
|---|---|
| backend test suite | **538 passed**, 1 deprecation warning (httpx/starlette) |
| schema validator | `ALL DDL AND INVARIANTS OK` |
| frontend typecheck | exit 0 |
| frontend production build | exit 0 |

The first frontend run failed on invalid characters in generated `.next/types` files and a
case-mismatched `.tsbuildinfo` path — leftovers from the interrupted earlier run, not a code
error. Deleting `frontend/.next` and rebuilding produced the clean results above.

## 7. Remaining limitations

* The 26 tokens stay flagged and keep the reduced confidence. The flag means "the two series
  disagree", which is still true; P10 changes only which series supplies the number.
* A pool that stops trading is normal, so the coverage rule will keep most mismatch tokens on the
  token series. A genuine bad token series is still detected by the mismatch flag, not by the
  choice of source.
* The 4-page resolve cap and the 2 stale `duplicate_pool` labels are unchanged. The next resolve
  run will continue this mint from page 9.
* 8 observation tokens were deferred by the P9 limit and are still due; 28 tokens are `EXCLUDED`.

## 8. Not done (by design)

No ingestion run, no provider call, no write to the live database, no budget change, no new
analytics feature, no deployment, no commit.
