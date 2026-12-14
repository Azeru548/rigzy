# Rigzy — P8 Ingestion Efficiency and Reliability

**Date:** 2026-12-12
**Scope:** audit of the P7 live cycle, request-cost changes, health reporting, pre-cycle estimate.
**Live database:** `var/soak/m8_soak.db` (schema v4). Read only in this phase, through a
read-only connection and through a backup copy. No row was written.
**No ingestion was run. No provider request was made.**

---

## 1. Why the first live cycle used 691 requests and not 538

P6 §3.4 estimated:

| Stage | P6 estimate | P7 actual | Difference |
|---|---|---|---|
| discover | 5 | 5 | 0 |
| resolve | ≤ 20 | 53 | **+33** |
| observe | ≤ 513 (171 tokens × 3) | 633 (211 tokens × 3) | **+120** |
| cohort_snapshot | 0 | 0 | 0 |
| **Total** | **≤ 538** | **691** | **+153** |

Two assumptions were wrong, and both came from counting the database *before* the cycle ran.

1. **Resolve is paged, not one call per mint.** `tokens/{mint}/pools` returns pages of 20 rows
   (`PAGE_SIZE`), and the job reads up to `DEFAULT_MAX_PAGES = 4` pages per mint. The estimate
   used "one call per unresolved mint", which is right only for a mint with 20 pools or fewer.
   P7 spent 53 calls on 42 mints (1.26 pages per mint on average); the run also had 42 mints to
   resolve, not the 20 in the estimate, because discovery in the same cycle added pools for new
   mints before resolve selected its work.
2. **Discovery runs before observe in the same cycle.** The estimate counted the 171 tokens that
   were due at preflight. `discover` then inserted 48 tokens, `resolve` resolved 42 of them, and
   `observe` (which selects its work at its own start) found 211 due tokens: 171 + 42 ≈ 213, of
   which 211 were inside the observation window. Three series calls each gives 633.

Nothing else was unexplained: all 691 calls returned HTTP 200, none were retries, and the ledger
shows 0 cache hits — correct for a first pass, because every body was new. The hour guard was
never at risk (691 of 1200), but the P6 stop rule ("exceeds the expected request budget") was met,
so no second cycle was run.

The lesson is the shape of the estimate, not the numbers: a fixed hand-written table cannot know
how many tokens discovery will add or how many pages a mint needs.

## 2. Audit of the seven areas

| Area | Finding |
|---|---|
| **Discovery pagination** | Page-based, stops on a short page (`< 20` rows) and on `max_pages`. `meta` is ignored because the live API returns `meta: {}`. Cost is fixed at 5 pages per run (`new_pools` 2, `megafilter` 2, `trending_pools` 1). Correct and already bounded; no change needed. |
| **Resolution and pool-list truncation** | Two real gaps. (a) A mint whose list hit the 4-page cap was **never looked at again**: the token was already `RESOLVED` and had no `unknown` pool, so the work list skipped it and the floor became permanent. (b) There was no page memory, so any re-run would restart at page 1. **Both fixed** (§3). |
| **Observation scheduling and due-token selection** | One pass per token per 55 minutes, newest launch first, 8-day funded window plus a 30-day one-time backfill. Correct per token — but **nothing bounded the number of tokens in one cycle**, so a discovery wave expanded the stage without limit (the +120). **Fixed** by the plan: observe runs to an explicit token limit and the rest stay due. |
| **HTTP caching and cache keys** | Key = `sha256(endpoint | path | sorted query)`; no key in a URL, cache key or body. TTLs: feeds 120 s, `token_pools` 6 h, open OHLCV 60 s, closed OHLCV immutable. Error bodies and empty OHLCV lists are never cached. `pool_detail` is uncached but no job calls it. This is already the right policy; the first cycle simply had nothing to reuse. A second resolve within 6 h already costs 0 calls for pages it already fetched (proved by a test). |
| **API request ledger and budget guard** | One `api_request` row per attempt (cache hits included, `credits_assumed=0`); the guard counts non-cache rows over 1 h and 24 h and fails closed with `BudgetExhausted`. Every job catches it and ends `partial`. Correct; unchanged. |
| **Partial-stage handling** | A `partial` outcome does not block dependents, which is right: P7's partial resolve still wrote 46 canonical pools and observe ran on them. |
| **Scheduler health reporting** | Wrong reaction: P7's recoverable `partial` resolve produced `failing` and **HTTP 503**, the same signal as a dead pipeline. **Fixed** (§3): `degraded` (recoverable, HTTP 200) is now separate from `failing` (HTTP 503). |

## 3. Changes made

### 3.1 A request estimate derived from the database (`backend/jobs/estimate.py`, new)

`estimate_cycle(conn, now, due=…)` computes, with **no provider call**:

* **discover** — the planned feed pages (5); a cached page costs 0.
* **resolve** — the real work list × expected pages per mint, from the pool rows already stored
  (`ceil(known pools / 20)`, capped at 4).
* **observe** — due tokens (the observe work list) + expected new tokens from the same cycle:
  mean `tokens_inserted` of the last 5 discovery runs × the mean `mints_resolved / mints_considered`
  of the last 5 resolve runs. This is the term P6 did not have.
* **cohort_snapshot** — 0.

It also reports the hour/day budget already used, whether the estimate fits, and the token limit
the observe stage may take.

### 3.2 The estimate bounds the cycle (`backend/jobs/schedule.py`)

`_run_once` builds the plan before running anything, logs it, puts it in the cycle report
(`"estimate"` in the JSON) and in the printed summary, and passes `observe_limit` to
`run_observe(..., limit=…)` → `ObserveOptions(limit=…)`. A token above the limit is **not
dropped**: it stays due, and the next cycle takes it first (newest launch first). `--dry-run`
now prints the same plan, so the cost of a cycle is known before it starts.

The plan is also clamped by the remaining hour and day budget, so a cycle cannot spend past the
guard: `observe_limit = min(planned tokens, remaining calls // 3)`.

### 3.3 Incomplete pool lists are resumed (`backend/jobs/resolve.py`)

* A truncated list writes its `pool_list_truncated` flag with `next_page=N` in the detail (the
  flag vocabulary is fixed by a schema CHECK, so no new flag value and no migration).
* The work list selects a truncated mint again while that detail is resumable, and
  `_fetch_pool_list(start_page=N)` continues at page N. The pages already read are in
  `http_cache` for 6 h (0 calls) and their rows are stored, so canonical selection still sees the
  full history.
* Pre-P8 flags (`stopped at the … page cap`) resume from the highest stored `page_index` + 1.
* A hard cap of 20 pages (400 pools) ends it: the mint is not resumed again, and the flag records
  the floor. Cost is bounded at 1 page per run per mint up to the cap.

### 3.4 Health separates recoverable partial from failure (`backend/app.py`, `backend/api/schemas.py`)

| Latest run | Stage status | Overall | HTTP |
|---|---|---|---|
| `ok`, inside interval | `fresh` | `healthy` | 200 |
| `partial` | `degraded` | `degraded` | **200** |
| `failed` | `failing` | `failing` | 503 |
| `ok`, older than interval | `stale` | `stale` | 503 |
| never produced data | `missing` | `failing` | 503 |

The `degraded` reason says the run was partial, quotes the run's error when there is one, and says
the stage wrote data and will retry. `LATEST_RUNS_SQL` now also returns the run's `error` for that
text. Existing fields and endpoints are unchanged; `degraded` is a new value of an existing string
field. The frontend does not read `/health/ingestion` (it uses `/health`), so no UI change.

### 3.5 Kept as is

Discovery pagination, cache policy and keys, `pool_detail` behaviour, ledger rows and budget
guards, the per-token 55-minute throttle, the 8-day window, and every metric and snapshot
computation. No endpoint, schema migration or infrastructure was added.

## 4. Expected request count for the next cycle

Measured with `python -m backend.jobs.schedule --db <copy of live db> --dry-run`
(a `sqlite3` backup copy, deleted afterwards; the live database was not opened for writing):

```
discover         5
resolve         20   (5 mints resumable past their page cap, 4 pages each)
observe        738   (246 tokens = 210 due + 36 expected new, 3 series each)
cohort_snapshot  0
total          763
```

Budget after the estimate: 437 of the 1200 hourly calls left; 10,546 of 12,000 daily calls left
(691 already spent today).
The plan fits, so no token would be deferred.

* 210 due, not 213: three `OBSERVING` tokens are older than the 8-day window and already have
  metrics, so the estimator (like observe itself) leaves them out.
* 36 expected new = mean `tokens_inserted` of the last five discovery runs (0, 55, 38, 39, 48 →
  36) × the resolve completion share of the last runs (46/46 = 1.0).
* The estimate is an upper bound on network calls: pages already cached cost 0. Later cycles fall
  to about 743 once the 5 resumes finish.

## 5. Remaining resolution gaps

* **26 `EXCLUDED` tokens** have no canonical pool by design (both legs major, or the pool is
  older than 30 days). They are not a gap to close; they are a classification.
* **5 mints carry `pool_list_truncated`** (`HSvd…`, `Hmonn…`, and three others) and will be
  resumed on the next approved run, up to the 20-page cap. What lies beyond page 20 stays a
  floor and is labelled as one.
* **Identity confidence:** 187 HIGH, 11 MEDIUM, 15 LOW, 26 none (the excluded tokens). The LOW
  and MEDIUM set shrinks as truncated lists complete; `series_mismatch` (21 tokens) also reduced
  confidence and is a data-quality signal, not a resolution failure.
* **The 2 incomplete mints from P7** are inside the resumable set, so they are addressed by the
  resume, not by a blind retry.

## 6. Verification

All checks ran on fixtures and on a database copy. No live ingestion, no provider call, no
scheduler started, no deploy.

| Check | Command | Result |
|---|---|---|
| Backend tests | `cd backend && ../.venv/Scripts/python -m pytest tests -q` | **531 passed** (521 before; 10 new) |
| Schema validation | `.venv/Scripts/python scripts/phase2_validate_schema.py` | `ALL DDL AND INVARIANTS OK` |
| Frontend typecheck | `cd frontend && npm run typecheck` | exit 0 |
| Frontend build | `cd frontend && npm run build` | exit 0 |
| Dry-run estimate | `python -m backend.jobs.schedule --db <copy> --dry-run` | 763 calls, exit 0, live DB untouched |

New tests: `backend/tests/test_p8_estimate.py` (estimate arithmetic, budget clamp, history-based
new-token count, report serialisation) and in `test_resolve.py` the resume test (page 1–4 full →
`next_page=5` → next run reads only page 5 and clears the flag), plus `test_api.py` for
`degraded` vs `failing` and `test_schedule.py` for the estimate in the cycle report. One existing
health test changed on purpose: a partial run is now `degraded` with HTTP 200, and a new test
pins that a `failed` run still returns 503.

## 7. Not done, on purpose

No cycle was run, so the new resume path, the observe limit and the `degraded` status are proven
by tests and a dry run, not by live data. The live database still holds the five old truncated
flags; the next approved cycle will resume them. The P6 estimate table is superseded by §4 of
this document.
