# M8 — production deployment, automated ingestion and soak test

Date: 2026-12-10. Author: Rigzy M8 work session.

## Deployment status: **not deployed**

The deployment configuration is complete and verified locally. The live deployment did **not**
happen, because this session has no credentials for the target platform:

| Blocker | Effect |
|---|---|
| No Fly.io CLI (`flyctl` absent) and no Fly token | Cannot create the app, the `rigzy_data` volume, set secrets, or push the API image |
| No Vercel CLI and no Vercel token | Cannot deploy the frontend, so there is no public frontend URL |
| Docker engine not running (`docker version` → connection refused) | The image could not be built locally either; the Dockerfile is unverified by a real build |
| No production domain | `CORS_ALLOW_ORIGINS` and `API_BASE_URL` cannot be set to their final values, so CORS is configured but not proven against the real origin |

Everything those credentials would drive is in the repository and tested:

* `fly.toml` — one machine, `[processes] api` + `scheduler`, volume mounted at `/data`,
  `force_https`, health check on `/healthz`, `min_machines_running = 1`.
* `backend/Dockerfile` — `python:3.12-slim`, non-root uid 10001, `/data` owned by that user,
  `DB_PATH=/data/rigzy.db`, container health check on `/healthz`.
* `.dockerignore` — no `.env`, no `*.db`, no `frontend/`, no tests in the image.
* README → *Deployment (M8)* has the exact `fly` command sequence, the secrets, and the backup and
  restore procedure.

Commands to run once credentials exist:

```bash
fly launch --no-deploy --name rigzy-api --region iad
fly volumes create rigzy_data --size 1 --region iad
fly secrets set COINGECKO_API_KEY=... CORS_ALLOW_ORIGINS=https://<frontend-domain>
fly deploy --ha=false
fly scale count api=1 scheduler=1
cd frontend && vercel --prod        # API_BASE_URL=https://rigzy-api.fly.dev
```

## What was built

### Ingestion scheduler (`backend/jobs/schedule.py`)

Four stages in dependency order, each calling the existing job function — no new business logic:

| Stage | Interval | Depends on | Source calls per run (observed) |
|---|---|---|---|
| `discover` | 30 min | — | 5 pages |
| `resolve` | 30 min | `discover` | 38–56 (only unresolved mints) |
| `observe` | 60 min | `resolve` | 282 (94 tokens, 55-minute per-token throttle) |
| `cohort_snapshot` | 60 min | `observe` | 0 (derived from stored metrics) |

Rules that are implemented and tested (`backend/tests/test_schedule.py`, 16 tests):

* **No overlap**: a stage does not start while an earlier run of it is `running`.
* **Crash recovery**: a `running` row older than two hours is closed as `failed` with
  `error='abandoned: …'`, then the stage may run. It is never treated as a success.
* **Order**: a failed stage blocks the rest of the cycle; the dependents are recorded `blocked`.
* **Freshness**: a stage with a recent `ok` run is skipped, so restarts cost nothing.
  `partial` is not fresh (the stage is due again next tick).
* **Budget**: the client's cap still stops the job; the cycle stops the chain on failure.
* **Exit codes**: 0 = all executed stages `ok`, 3 = partial or blocked, 1 = failed.
* **Daily backup**: one verified backup per UTC day into `--backup-dir`, pruned to 7 files.

### Health split (the M8 correction)

The old `/health` mixed liveness with job freshness and returned 503 when an observe run was the
least bit old. That is now two endpoints:

| Endpoint | Answers | 503 when |
|---|---|---|
| `GET /health` (`/healthz`) | can the process read the database | the database is missing or unreadable |
| `GET /health/ingestion` | is each stage fresh, and if not, why | any stage is `stale`, `failing` or `missing` |

`/health/ingestion` returns, per stage: `status` (`fresh` / `stale` / `failing` / `missing`),
`last_completed`, `last_run`, `age_seconds`, and a plain-language `reason`; plus
`failed_runs_24h` and `partial_runs_24h`. Staleness is measured from the last run that reached the
source (`ok` or `partial`), while health is decided by the outcome: a partial run resets the clock
and still keeps the endpoint at 503 with "The latest resolve run was partial."

The Fly health check points at `/healthz`, so a late job never restarts the API.

### Backup and restore (`scripts/backup_db.py`, `scripts/restore_db.py`)

* Online backup API (consistent while jobs write), written to `*.partial` and renamed.
* `PRAGMA integrity_check` on the copy; the copy is rejected if it fails or has no schema version.
* Restore verifies first, refuses to overwrite without `--force`, removes stale `-wal`/`-shm`.
* 6 tests in `backend/tests/test_backup.py`.

### Frontend defect found and fixed

With the API down, the production build returned a bare `500 Internal Server Error` page: the
server component threw, so Next.js replaced the whole page and the `error.tsx` boundary never ran
for a server failure. The token page now catches every API failure and renders the same
"Read error / The launch data could not be read." panel inside the page, with a `Try again` link
and the mint. Verified: API stopped, a fresh URL returned **HTTP 200** with that panel.
`error.tsx` keeps the same styling for unexpected client errors.

## Pipeline evidence (real run, real API)

First full cycle on a copy of the M7 database (`var/soak/m8_soak.db`), 2026-12-10 13:26:42 →
13:30:01 UTC (3 min 19 s):

| Stage | Outcome | Effect |
|---|---|---|
| `discover` | `ok` | 5 pages, 100 records, 55 new tokens, 56 new pools |
| `resolve` | `partial` | 48 mints, 213 pools inserted, 48 canonical, 1 `resolved_incomplete` (truncated pool list — the honest partial) |
| `observe` | `ok` | 94 tokens observed, 282 calls, 564 metric rows |
| `cohort_snapshot` | `ok` | 35 subjects, 61 snapshots |
| backup | written | `var/soak/backups/rigzy-20261210.db`, integrity ok |

Total: 386 API calls, 0 budget exhaustion, 0 failed runs.

## Soak test: **57 minutes observed, 24 hours not reached**

Scheduler in long-running mode (`--tick 60`) against `var/soak/m8_soak.db`, 13:32:53 → 14:31 UTC
(the last stage finished at 14:31; the last cycle summary written to the log is 14:22:56).
**Observed duration: about 57 minutes.**

| Measure | Value |
|---|---|
| Cycles logged | 50 (one per minute) |
| Stage runs inside the soak window | 7 |
| Stage runs in the first forced cycle (13:26, before the soak) | 4 |
| Outcomes inside the soak window | 7 `ok`, 0 `partial`, **0 failed** |
| Outcomes in the first forced cycle | 3 `ok`, 1 `partial` (truncated pool list) |
| API calls inside the soak window | **477** |
| API calls including the first forced cycle | 820 |
| Cache hits | 0 |
| Budget exhaustion | 0 |
| Tokens | 59 → 191 |
| Candles | 1,215 → 2,442 |
| Metrics | 270 → 792 |
| Snapshots | 55 → 178 |
| Request ledger rows | 1,090 |

The 477 calls split as: resolve 0 (nothing new), discover 5, resolve 38, observe 390, cohort 0,
discover 5, resolve 39. Why 50 cycles made only 7 runs: freshness. After a stage ran, it was skipped
until its interval expired; then `discover` (5 calls) and `resolve` (38–39 calls for the newly
discovered mints) ran again. That is the "no unnecessary repeated calls" requirement working as
designed. The jump to 390 calls at 14:26 is `observe`: the 60-minute interval had passed and 130
tokens were due a refresh.

**Limit: 57 minutes is not a 24-hour soak.** The remaining verification is a continuous 24-hour
run (about 48 discover, 48 resolve, 24 observe and 24 cohort runs, est. 15–20k calls at the
observed rate of about 500 calls per hour including one observe pass). To continue:

```bash
set -a; . ./.env; set +a
./.venv/Scripts/python -m backend.jobs.schedule --db var/soak/m8_soak.db \
    --backup-dir var/soak/backups --tick 60 >> var/m8/soak.log 2>&1
```

## Frontend verification (production build, real API)

Production build served on `:3002` against the API at `:8010`, database = soak DB.

* `scripts/verify_frontend.py` — landing, token page, invalid mint and unknown token compared with
  the API payloads: **exit 0**. Every computed `display` string, every non-computed status text and
  every benchmark percentile/reason on the page matched the API.
* 390 px: `scrollWidth 375` (no horizontal overflow), tiles stack at 343 px, the coverage table
  scrolls inside its own box (680 px table in a 341 px box, `overflow-x: auto`), the 44-character
  mint wraps (`overflow-wrap: anywhere`), `body` background `rgb(18,18,18)`.
* 1440 px: `main` 1080 px, no overflow, four tiles of 249 px and two half-width panels of 510 px,
  table 1030 px in a 1032 px box.
* Invalid mint (`/token/not-a-mint`): 200, "That is not a Solana mint address. A mint is 32 to 44
  base58 characters…".
* Unknown mint: API `404 TOKEN_NOT_OBSERVED`, page shows "Rigzy has not observed this mint."
* Error state: 200 with the read-error panel (see above).
* Stale-while-error: while the API was down, pages already generated were still served from the
  Next data cache; the freshness line on the page stays the source of truth for age.

**Not verified:** no screenshots — the Desktop browser window is not drawn, so `preview_debug
screenshot` failed again. The layout figures above come from DOM measurement, not from looking at
the page. Loading skeleton and `error.tsx` were not visually reviewed.

## Security checks

| Check | Result |
|---|---|
| Secrets in Git | `git log --all -S <key>` found nothing; `.env` is ignored; no key in `fly.toml` or the Dockerfile |
| Secrets in responses | `/health`, `/health/ingestion`, token, metrics and benchmarks contain no path, no key, no ledger row; tested |
| CORS | allowlist from `CORS_ALLOW_ORIGINS`, `GET` only, preflight verified for `http://localhost:3000` |
| Mint validation | base58, 32–44 chars, 422 `INVALID_MINT` before any query |
| Read-only API | `PRAGMA query_only = ON` on every request connection; no write route |
| SQL | all statements parameterized, all in `backend/db/repo.py` |
| Volume permissions | `/data` created and owned by uid 10001 in the image; WAL needs that write access |
| Job concurrency | single scheduler process, `ingest_run` guard, abandoned-run takeover |
| Request budget | client caps unchanged; scheduler stops the chain on exhaustion |

## Test results

| Check | Result |
|---|---|
| `pytest -q` | **387 passed** (358 in M7 + 16 scheduler + 6 backup + 7 new health tests) |
| `scripts/phase2_validate_schema.py` | ALL DDL AND INVARIANTS OK |
| `migrate --check` on the soak database | version 2, invariants ok |
| `npm run typecheck` | exit 0 |
| `npm run build` | exit 0, Next.js 15.5.29 |
| `scripts/verify_frontend.py` | exit 0 |

## Cost (published list prices, not an invoice)

| Item | Price |
|---|---|
| Fly machine `shared-cpu-1x` 512 MB, always on | $3.69/month |
| Fly volume 1 GB | $0.15/month |
| Vercel Hobby | $0 (non-commercial) / Pro $20 per seat |
| CoinGecko on-chain plan | **unknown** — depends on the plan behind the key; the scheduler's call volume is the driver |

Rough total: about **$4/month** for hosting, plus the CoinGecko plan.

## Known limitations

* **Not deployed.** No public URLs exist. Every statement about "production" here means the
  production build and configuration run locally.
* **Soak is 57 minutes, not 24 hours.**
* No Docker image build: the Docker engine was not running, so the Dockerfile is written and
  reviewed but never built. First `fly deploy` is the real test of it.
* `resolve` can stay `partial` indefinitely while any mint has a truncated pool list, and the health
  endpoint will keep reporting `failing` until a clean run. That is intended, but it means a single
  permanently incomplete mint holds the stage out of "healthy".
* Cache hits were 0 across the soak: every run used fresh URLs (`before_timestamp` changes each
  hour) and no `pool_detail` URL repeated inside its TTL. The cache is correct but inert at this
  call mix; it matters only within a single run.
* No alerting. Health is pull-only (`/health/ingestion`); nothing pages a human.
* `freeze_mature` and `cleanup` (spec §5.2) remain unimplemented; old cohort snapshots accumulate.
  The daily backup is pruned, the database is not.
* The API and the scheduler share one machine: a redeploy briefly stops ingestion (about 30 s), and
  the next tick recovers because every stage re-derives its work.
* Not committed. The change waits for review of the deployment configuration and secrets handling.
