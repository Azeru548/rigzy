# Rigzy — P7 Controlled Live Ingestion (run 1)

**Date:** 2026-12-12
**Target database:** `var/soak/m8_soak.db`
**Cycle:** 2026-12-12T13:06:11Z → 2026-12-12T13:17:08Z (10 m 57 s)
**Command:** `python -m backend.jobs.schedule --db var/soak/m8_soak.db --once --report var/p7_cycle.json`
**Result:** one cycle completed; three stages `ok`, `resolve` ended `partial`. **The cycle exceeded its
request estimate (691 vs ≤538), so no further cycle was run.**

---

## 1. Preflight

| Check | Result |
|---|---|
| Procedure read | `research/P6_PRODUCTION_READINESS.md` §3 followed |
| Target path | `var/soak/m8_soak.db` (6,139,904 bytes) |
| Schema before | `user_version 3`, pending `[4]`, 12 tables / 3 views |
| Migration path | `init_db` applied migration `4 forward_observations` during the `--dry-run` |
| Schema after migration | `user_version 4`, 14 tables, `ALL DDL AND INVARIANTS OK` |
| Scheduler running | No. Only two `uvicorn` processes on 127.0.0.1:8010 (API against `p2_measure.db`) |
| Budget before | hour 0 / 1200, day 0 / 12000 (last provider request 2026-12-10) |
| API key | present in `.env`; loaded with `set -a; . ./.env; set +a` |

Dry run reported all four stages due and spent no provider calls.

## 2. Backup

* Path: `var/soak/backups/manual-pre-p7.db`
* Size: 6,139,904 bytes (5.86 MB)
* Verified by `scripts/backup_db.py`: `PRAGMA integrity_check` = ok, `user_version` 3
* Restore rehearsed with `scripts.restore_db.restore_database` onto a temp file: version 3,
  191 tokens, 1090 `api_request` rows, no `pool_flow_snapshot` table, integrity ok. Temp file deleted.

Baseline counts:

| Table | Before |
|---|---|
| token | 191 |
| unresolved tokens | 20 |
| pool | 656 |
| metric | 1316 |
| candle | 2442 |
| cohort_snapshot | 178 |
| cohort_cell | 7 |
| api_request | 1090 |
| http_cache | 1013 |

## 3. Cycle result

| Stage | Outcome | Calls | Key counters |
|---|---|---|---|
| discover | ok | 5 | 100 records, 5/5 pages, 48 tokens inserted, 53 pools inserted, flow 600, reserve 100 |
| resolve | partial | 53 | 42 mints, 42 resolved, 2 incomplete, 10 expansion, flow 2016 |
| observe | ok | 633 | 211 tokens, 633/633 series ok, 269 metrics computed, 2110 metric rows, 3418 candles inserted |
| cohort_snapshot | ok | 0 | 80 tokens, 146 snapshots computed, 147 written, 0 failures |

`resolve` was `partial` because 2 of 42 mints returned incomplete pool data. No mint failed.
A later resolve run can complete them; the stage is not blocked.

## 4. Validation

| Item | Value |
|---|---|
| Provider requests | **691** (all HTTP 200, 0 errors, 0 × HTTP 429) |
| Cache hits | 0 (the 61 `cache_hit=1` rows all predate this cycle) |
| Requests by endpoint | pool_ohlcv 422, token_ohlcv 211, token_pools 53, new_pools 2, megafilter 2, trending_pools 1 |
| Slowest request | 7,055 ms |
| Hour budget after | 691 / 1200 used — 509 left |
| Day budget after | 691 / 12000 used — 11,309 left |
| Discovery | 48 tokens and 53 pools added; 100 records from 5 pages |
| Resolution | 42 resolved (40 HIGH, 2 MEDIUM confidence), 2 incomplete, 0 failed |
| Metrics | 269 computed this cycle; table 1316 → 2126 |
| Candles | 2442 → 5860 |
| Flow snapshots | 0 → 2616 rows across 350 pools |
| Reserve snapshots | 0 → 436 rows across 350 pools |
| Cohort snapshots | 178 → 325; cohort cells 7 → 13 |
| Tokens | 191 → 239; unresolved 20 → 26 (new tokens from this same cycle) |
| Database size | 6,139,904 → 10,915,840 bytes (+4,775,936, +77.8%) |
| Integrity | `PRAGMA integrity_check` ok; validator `ALL DDL AND INVARIANTS OK` |

New computed metrics this cycle: price 1h 86, 6h 40, 24h 26, 7d 1, max drawdown 16, time to peak
16, intraday range 27, volatility 27, volume decay 1.

`/health/ingestion` (API on 127.0.0.1:8011 against this database):

* discover `fresh`, observe `fresh`, cohort_snapshot `fresh`
* resolve `failing` — "The latest resolve run was partial."
* overall `ok:false`, HTTP 503, `failed_runs_24h 0`, `partial_runs_24h 1`

Read path:

* API `GET /api/tokens/23JeTLFF3vnk32dCr3oBEA8F2NztdpscQeMhnfpTpump` returns flow
  (4 observations, 8 buys / 10 sells / $50.51, last 13:06:38Z), reserve series and 6 cross-pool
  windows.
* Frontend (production build served with `API_BASE_URL=http://127.0.0.1:8011`) returns HTTP 200 for
  the same page and renders the symbol, "Buys / sells, 24h rolling" values, cross-pool activity and
  historical benchmarking. The stale banner is absent, which is correct: the last observe run is
  fresh.

## 5. Stop conditions

| Condition | Triggered | Detail |
|---|---|---|
| Budget guard exhausted | no | 691 of 1200 hourly |
| Unexpected 429 | no | 0 responses |
| Database integrity failure | no | integrity ok, validator ok |
| Unexpected migration or data loss | no | v3 → v4 as planned; all baseline counts kept |
| Exceeds expected request budget | **yes** | 691 vs ≤538 |

The estimate assumed 171 due tokens. `discover` runs first in the cycle and added 48 tokens, so
`observe` found 211 tokens and spent 633 calls. The overspend stayed inside the hard cap, but the
condition was met, so the pipeline was not run again and no scheduler was started.

## 6. Rollback point

`var/soak/backups/manual-pre-p7.db` (schema v3). To revert:

```bash
python scripts/restore_db.py --from var/soak/backups/manual-pre-p7.db --db var/soak/m8_soak.db --force
```

Rehearsed on a temp file; restoring this backup loses the cycle's collection (approximately 700
provider calls) but no earlier data.
