# Rigzy — P6 Production Data Readiness

**Date:** 2026-12-12
**Commit audited:** `5f2d929` (P4 + P5 committed; P6 doc follows in the next commit).
**Scope:** ingestion audit, freshness contract, and a controlled live-run procedure. **No ingestion
was started and no provider call was made during this audit.**

---

## 1. Ingestion readiness audit

Code reviewed: `backend/jobs/schedule.py`, `discover.py`, `resolve.py`, `observe.py`,
`cohort_snapshot.py`, `flow.py`, `backend/sources/client.py`, `backend/app.py`.

| Requirement | How it is enforced | Finding |
|---|---|---|
| Stages run in order | `ORDER = (discover, resolve, observe, cohort_snapshot)` in one cycle loop | OK |
| A failure stops dependents | `run_cycle` marks every later stage `blocked` after a `failed` outcome (`requires` + the early `break`) | OK. A `partial` outcome does not block, by design |
| No overlapping runs | `is_running()` checks for any `running` row; an over-long run is reclaimed as `failed` after `ABANDON_AFTER` (2 h) | OK, single scheduler process only |
| Retries do not duplicate observations | P2 natural keys `(pool_address, observed_ts, window)` and `(pool_address, observed_ts)`; `observed_ts` is the body's `fetched_at`; inserts are `ON CONFLICT DO NOTHING` | OK. A retry of the same body inserts nothing. A genuinely new fetch is a new observation, which is correct |
| Budget is enforced | `Client._assert_budget()` counts non-cache `api_request` rows for 1 h and 24 h and raises `BudgetExhausted` at 1200 / 12000; every job catches it and ends `partial` | OK, fail-closed |
| Flow and reserve come from existing responses | P2 hooks in `discover` and `resolve` reuse the body already fetched; `api_request` is untouched | OK |
| Health reports stale/failed stages | `/health` = liveness only; `/health/ingestion` = per-stage `fresh / stale / failing / missing` with a reason and 503 when not healthy | OK. Confirmed 503 on the current database because the last runs are from 10 December |

**Residual risks (not blockers, no code change made):**

1. `cohort_snapshot` reads stored metrics, so it can complete while `observe` is stale if
   `observe` was `fresh` in that cycle. `/health/ingestion` still reports `observe` as stale.
2. A `partial` discover run is retried on the next tick (freshness uses `ok` only). This is
   deliberate: a partial page fetch should be retried, and the cache makes the retry cheap.
3. The scheduler is one process. Two scheduler processes pointed at one database are not guarded
   against; run exactly one (the `fly.toml` process model does this).
4. `flow` and `reserve` tables do not exist in the real soak database yet. The first scheduler run
   applies migration 0004; the backup taken first is the rollback point.

## 2. Freshness contract

Expected age is measured from the source clock of the value, never from the row write time.

| Data | Produced by | Expected age | Fresh | Stale | Where the reader sees it |
|---|---|---|---|---|---|
| Token discovery | `discover`, 30 min | 30 min | ≤ 35 min | > 60 min | `/health/ingestion`; token `launch_ts` is immutable |
| Price metrics | `observe`, 60 min (55 min per token) | 60 min | ≤ 65 min | > 2 h | Metric `computed_at`, page "Last observe run", stale banner |
| Trading flow | feed body at `fetched_at` | wherever a pool appears in a feed | ≤ 2 h | > 6 h | `observed_at` per window, flow section |
| Reserve | same body | same as flow | ≤ 2 h | > 6 h | `first/last observed`, flow section |
| Cross-pool activity | derived from flow | same as flow | ≤ 2 h | > 6 h | `observed_at`, `period_start`, coverage note |
| Historical benchmarks | read-time over stored metrics | follows the price metric; peers hourly | subject metric ≤ 2 h | > 2 h | stale banner + per-entry counts |

**Labelling rule.** The token page now shows a banner ("These values are not current") when the
last observe run is missing, not `ok`, or older than two hours. Every block also prints its own
observation time. A block is never described as live.

## 3. Controlled live-run procedure

**Do not start this without explicit approval.** All commands run from the project root. The API
and site are already running against the copy; the live run must use its own paths.

### 3.1 Before (record the baseline)

```bash
python -m backend.db.migrate --status --db var/soak/m8_soak.db
python - <<'PY'
import sqlite3
c = sqlite3.connect("file:var/soak/m8_soak.db?mode=ro", uri=True)
for label, sql in {
    "tokens": "SELECT count(*) FROM token",
    "unresolved": "SELECT count(*) FROM token WHERE canonical_pool IS NULL",
    "api_requests": "SELECT count(*) FROM api_request",
    "last_request": "SELECT max(requested_at) FROM api_request",
    "http_cache": "SELECT count(*) FROM http_cache",
}.items():
    print(label, c.execute(sql).fetchone()[0])
PY
```

Measured on 2026-12-12: tokens 191, unresolved 20, api_requests 1090, http_cache 1013, schema v3.

### 3.2 Backup (mandatory, verified)

```bash
python scripts/backup_db.py --db var/soak/m8_soak.db --out var/soak/backups/manual-pre-p6.db
```

The script uses the SQLite online backup API and verifies the copy. Stop if it returns non-zero.

### 3.3 One controlled cycle

```bash
python -m backend.jobs.schedule --db var/soak/m8_soak.db --once --report var/p6_cycle.json
```

* `--once` runs one cycle and exits. **Never** run without `--once` for this test.
* Freshness, overlap checks, dependency blocking and budget guards apply exactly as in production.
* Do not add `--force` on the first run.
* Run at most one cycle per hour so the 1200/hour cap is a hard ceiling, not a suggestion.

### 3.4 Expected API budget for one cycle

| Stage | Estimate | Basis |
|---|---|---|
| discover | 5 | new_pools 2 pages, megafilter 2, trending 1 |
| resolve | ≤ 20 | one `token_pools` call per unresolved mint |
| observe | ≤ 513 | 171 due tokens × 3 calls (token hour, pool hour, pool day) |
| cohort_snapshot | 0 | stored metrics only |
| **Total** | **≤ 538** | under the 1200/hour and 12000/day caps |

Cached responses reduce this. A pool list page that is already in `http_cache` costs 0 credits.

**Superseded by P8.** This hand-written table cannot know how many pages a mint needs or how many
tokens discovery adds in the same cycle; the P7 cycle spent 691 calls for that reason. The
scheduler now derives the estimate from the database before each cycle (`--dry-run` prints it).
See `research/P8_INGESTION_EFFICIENCY.md` §1 and §4.

### 3.5 Verify the result

```bash
python - <<'PY'
import sqlite3
c = sqlite3.connect("var/soak/m8_soak.db")
for label, sql in {
    "schema": "PRAGMA user_version",
    "tokens": "SELECT count(*) FROM token",
    "unresolved": "SELECT count(*) FROM token WHERE canonical_pool IS NULL",
    "flow_rows": "SELECT count(*) FROM pool_flow_snapshot",
    "reserve_rows": "SELECT count(*) FROM pool_reserve",
    "api_requests": "SELECT count(*) FROM api_request",
    "429s": "SELECT count(*) FROM api_request WHERE http_status = 429",
    "failed_runs": "SELECT count(*) FROM ingest_run WHERE outcome = 'failed'",
}.items():
    print(label, c.execute(sql).fetchone()[0])
PY
curl -s http://127.0.0.1:8010/health/ingestion | head -c 400
```

Accept when: the cycle report is `ok` (or `partial` with an explicit budget reason), `429 = 0`,
flow and reserve counts are non-zero, and every stage reads `fresh`.

### 3.6 Rollback

1. Stop the scheduler (Ctrl+C, or stop the process) so nothing writes during the restore.
2. Restore the pre-run backup:

   ```bash
   python scripts/restore_db.py var/soak/backups/manual-pre-p6.db var/soak/m8_soak.db
   ```

3. Confirm `PRAGMA user_version` is 3 and `api_request` is back to the baseline count.
4. Restart the API against the restored file.

The backup is a complete SQLite database, so the rollback is exact. Cached responses are lost only
if they were written after the backup, which costs calls but loses no user-visible data.

## 4. Remaining blockers before real use

1. No live cycle has been executed. Ingestion is unproven against the real database and the paid
   budget until the approved run above succeeds.
2. 20 tokens are unresolved and 171 are due for observation; the first cycle is the largest one.
3. 7-day price, maximum drawdown, time to peak and volume decay have no computed values in the
   stored data. They will stay "not measured" until tokens age through those windows.
4. The Analyst entitlement expires 2026-12-31. After that, discovery and observation stop unless a
   paid plan or the keyless fallback is chosen.
5. `http_cache` is 1013 rows and grows with every distinct query. Retention for it is still manual.
6. The frontend needs JavaScript to reveal the server-rendered page; with JavaScript blocked a user
   sees the loading state only.
