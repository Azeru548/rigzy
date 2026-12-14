# Rigzy — P9 Controlled Second Live Cycle

**Date:** 2026-12-12
**Database:** `var/soak/m8_soak.db`, schema v4
**Cycle:** 2026-12-12T16:08:56Z → 16:16:03Z (7 m 07 s)
**Command:** `python -m backend.jobs.schedule --db var/soak/m8_soak.db --once --report var/p9_cycle.json`
**Result:** one cycle completed. `discover`, `observe`, `cohort_snapshot` = `ok`; `resolve` = `partial`
(1 of 46 mints incomplete). Scheduler exit code 3 (partial). **No further cycle was run.**

---

## 1. Preflight

| Check | Result |
|---|---|
| P7 and P8 reports read | `research/P7_LIVE_RUN_REPORT.md`, `research/P8_INGESTION_EFFICIENCY.md` |
| Schema | `PRAGMA user_version` = 4; migrations 1–4 applied; `integrity_check` ok |
| Scheduler / ingestion | none. Two `python -m uvicorn` read APIs (8010, 8011); no `schedule` process; `ingest_run` had no `running` row |
| Previous backup | `var/soak/backups/manual-pre-p7.db` (v3, the P7 rollback point) and `rigzy-20261210.db` |
| New backup | `var/soak/backups/manual-pre-p9.db`, 10,915,840 bytes (10.41 MB), verified by `scripts/backup_db.py` (`integrity ok`, `user_version` 4, 239 tokens, 1781 `api_request` rows) |
| Dry-run estimate on the live DB | 763 calls: discover 5, resolve 20 (5 mints), observe 738 (246 tokens), cohort 0 |
| Budget before | hour 0 / 1200, day 691 / 12000 (last provider request 13:16:48Z) |

Baseline counts:

| Table | Before |
|---|---|
| token | 239 |
| unresolved mints (no canonical pool) | 26 |
| pool | 999 |
| metric | 2126 |
| candle | 5860 |
| pool_flow_snapshot | 2616 |
| pool_reserve | 436 |
| cohort_snapshot | 325 |
| cohort_cell | 13 |
| api_request | 1781 |
| http_cache | 1699 |
| database size | 10,915,840 bytes |

## 2. Budget decision

* Estimate 763 calls. Hour: 763 ≤ 1200 (0 used). Day: 691 + 763 = 1454 ≤ 12000.
* The scheduler computes the estimate before the cycle, passes its token limit to `observe`, and
  clamps that limit by the remaining hour and day budget (`backend/jobs/schedule.py`,
  `backend/jobs/estimate.py`). Work above the limit stays due for the next cycle; it is not
  dropped. Covered by tests `test_the_estimate_is_bounded_by_the_remaining_hour_budget` and the
  observe `limit` path.
* Budget caps were not changed. The estimate fit, so the cycle ran.

## 3. Actual versus estimated

| Stage | Estimate | Actual | Difference |
|---|---|---|---|
| discover | 5 | 5 | 0 |
| resolve | 20 | 55 | **+35** |
| observe | 738 | 738 | 0 |
| cohort_snapshot | 0 | 0 | 0 |
| **Total** | **763** | **798** | **+35 (+4.6%)** |

The difference has one cause: **the estimate is computed before `discover` runs**, so the resolve
term only counted the 5 resumable mints. Discovery inserted 43 new tokens in this cycle, and
`resolve` then worked through 46 mints (5 resumed + 43 new, with overlap), which cost 55 calls.
The observe term already predicts 36 new tokens from history, and it was exact (246 tokens, 738
calls). This is the same class of miss as P7's 691, one stage earlier; it is bounded, explained,
and inside the hourly guard, so the stop condition "unexpected request growth" was not met. A
later fix would add the expected new mints to the resolve term.

## 4. Request ledger

| Item | Value |
|---|---|
| Provider requests (network) | **798** |
| Cache hits | 0 |
| Retried rows (`attempt > 1`) | 0 |
| HTTP 429 | 0 |
| HTTP 4xx / 5xx | 0 |
| Transport errors | 0 |
| Slowest request | 2,407 ms |

By endpoint: `pool_ohlcv` 492, `token_ohlcv` 246, `token_pools` 55, `new_pools` 2,
`megafilter` 2, `trending_pools` 1.

Zero cache hits is correct for this cycle: the OHLCV windows are new, the 5 resumed token-pool
lists were last cached more than 6 h ago, and every feed page is new.

## 5. Stage results

**discover — ok, 5 calls.** 100 records from 5/5 pages. 43 tokens and 43 pools inserted; 0
rejected, 0 unresolved. Flow 600 rows, reserve 99 rows.

**resolve — partial, 55 calls.** 46 mints considered, 46 resolved (45 HIGH, 1 MEDIUM), 1
incomplete, 0 failed. 5 mints resumed past their page cap (`mints_resumed` = 5); 301 pools
fetched, 169 new, 132 updated; siblings 546, expansions 18; 45 canonical pools changed, 6 launch
times moved earlier. Flow 1806 rows, reserve 301 rows.

Resumed truncated pool lists:

| Item | Value |
|---|---|
| Mints resumed | 5 |
| Completed by this run (flag cleared) | 4 |
| Still truncated | 1 — `4it4auVMDWy5Bf4VhvYPhfV4LERvei5sTmyeKm5fj1Ru`, `next_page=9` (pages 1–8 read; the count is a floor) |
| Truncated flags after the cycle | 1 (was 5) |

The 1 remaining mint is not a failure: its list continues on the next run from page 9, up to the
20-page hard cap.

**observe — ok, 738 calls.** 246 tokens considered and observed, 738/738 series ok, 0 failed.
Candles: 641 inserted, 133 updated, 3,885 already closed (immutable). 234 metrics computed and
2,460 metric rows written. 23 tokens had a token/pool series mismatch, and confidence dropped one
level for those 23.

Deferred observation tokens: the observe limit was 246. There were 254 eligible tokens at the
start of the stage, so **8 tokens were deferred**; all 8 remain due and the next cycle takes them
first. No token was dropped.

New computed values this cycle include price 1h 87, 6h 35, 24h 23; max drawdown 10; time to peak
10; intraday range 23; volatility 23; inactivity 23; volume decay and 7-day price not yet elapsed
for all 246 tokens.

**cohort_snapshot — ok, 0 calls.** 84 tokens processed, 150 snapshots computed, 151 written, 0
failures; 12 cells computed, 13 written. Levels: EXACT 51, WEEK 80, MONTH 6, DROP_DEX 9,
DROP_QUOTE 5. One 7-day snapshot is `ACCUMULATING`.

## 6. Data and integrity

| Item | Before | After | Change |
|---|---|---|---|
| token | 239 | 282 | +43 |
| unresolved mints | 26 | 28 | +2 |
| pool | 999 | 1211 | +212 |
| metric | 2126 | 2536 | +410 |
| candle | 5860 | 6501 | +641 |
| pool_flow_snapshot | 2616 | 5022 | +2406 |
| pool_reserve | 436 | 836 | +400 |
| cohort_snapshot | 325 | 476 | +151 |
| cohort_cell | 13 | 13 | 0 |
| api_request | 1781 | 2579 | +798 |
| http_cache | 1699 | 2492 | +793 |
| database size | 10,915,840 | 14,467,072 | +3,551,232 (+32.5%) |

Flow and reserve rows cover 646 distinct pools (350 before).

Integrity: `PRAGMA integrity_check` ok; `scripts/phase2_validate_schema.py` →
`ALL DDL AND INVARIANTS OK`. Schema stayed at v4; no migration ran.

Token states after the cycle: 254 `OBSERVING`, 28 `EXCLUDED`. Confidence: 227 HIGH, 7 MEDIUM,
20 LOW, 28 none (the excluded tokens).

## 7. Health

`GET /health/ingestion` **with the current code** (in-process `TestClient` against the live
database): **HTTP 200**, `ok: true`, `status: degraded`.

| Stage | Status |
|---|---|
| discover | fresh |
| resolve | **degraded** — "The latest resolve run was partial. It wrote data and will retry, so the stage is recoverable, not failing." |
| observe | fresh |
| cohort_snapshot | fresh |

`failed_runs_24h` 0, `partial_runs_24h` 2 (P7 and P9).

The long-running API on port 8011 was started before the P8 change, so it still answers 503 with
`failing` and the old reason. It must be restarted to serve the new status; it was not restarted
here.

## 8. Stop conditions

| Condition | Triggered | Detail |
|---|---|---|
| Budget exhaustion | no | 798 of 1200 hour; 1489 of 12000 day |
| Unexpected 429 | no | 0 |
| Integrity failure | no | integrity ok, validator ok |
| Unexpected request growth | no | +35 over estimate (4.6%), fully explained by same-cycle discovery → resolve |

Budget after the cycle: **402 of 1200 hourly calls left**, **10,511 of 12,000 daily calls left**.

## 9. Rollback point

`var/soak/backups/manual-pre-p9.db` (schema v4, 239 tokens, 1781 `api_request` rows, verified).
To revert:

```bash
python scripts/restore_db.py --from var/soak/backups/manual-pre-p9.db --db var/soak/m8_soak.db --force
```

Restoring it loses this cycle's collection (798 provider calls) and no earlier data.

## 10. What is left

* 1 truncated pool list (`4it4au…`) resumes from page 9 on the next approved run.
* 8 observation tokens are deferred and due now.
* 28 tokens are `EXCLUDED` by rule (major pair or older than 30 days), not a gap.
* 20 LOW and 7 MEDIUM confidence tokens; 26 tokens carry `series_mismatch`.
* The resolve estimate misses mints that discovery adds in the same cycle; a later change can add
  the expected new mints to that term.

No deployment, no new provider endpoint, no schema change and no additional cycle was made.
