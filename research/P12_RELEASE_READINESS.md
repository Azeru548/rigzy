# P12 — Release Readiness Report

Date: 2026-12-14. Scope: prepare the P11-verified product for deployment. No ingestion, no provider
call, no infrastructure, no commit.

## 1. Uncommitted work inspected

| File | Origin | Verdict |
|---|---|---|
| `backend/api/deps.py` | P11 | the thread fix; correct, tested |
| `backend/api/schemas.py` | P8 | `degraded` status documented; no behaviour change beyond comments |
| `backend/app.py` | P8 | `degraded` handling in ingestion health; correct |
| `backend/db/repo.py` | P8 | selects `error` for the health reason; correct |
| `backend/jobs/schedule.py` | P8 | cycle estimate, bounded observe; correct |
| `backend/tests/test_api.py` | P11 | new thread regression test |
| `backend/tests/test_schedule.py` | P8 | estimate assertions |
| `research/P6_PRODUCTION_READINESS.md` | P8 | notes only |
| `research/P7`, `P8`, `P9`, `P11` reports | P7–P11 | untracked documentation, should be committed |

Scan result: no `pdb`, no `breakpoint()`, no `TODO`/`FIXME`, no debug `print()`, no key or secret
literal, no temporary file, no commented-out code in the diff.

## 2. Fixes applied in P12

### Blocker: the Fly configuration could not deploy

`fly.toml` declared two process groups (`api`, `scheduler`) with one `[mounts]` block. Fly runs
each process group in its own Machine, and a volume attaches to exactly one Machine, so the
scheduler Machine could not mount `rigzy_data`. The deploy fails with
`Process group 'scheduler' needs volumes with name 'rigzy_data'`.

Fix:

* `backend/start.sh` (new): one container runs the API and the scheduler. If the API exits, the
  container exits and Fly restarts the Machine. If the scheduler exits, it restarts after 60 s and
  the API keeps serving stored data.
* `backend/Dockerfile`: `CMD` is now `sh /app/backend/start.sh`; the script is made executable
  before the image drops to the `rigzy` user.
* `fly.toml`: no `[processes]` section, `max_machines_running = 1`, `BACKUP_DIR` added to `[env]`.

### Repository hygiene

`.gitignore` now ignores `.agents/`, `.impeccable/`, `.freebuff/` and `.vercel/`. The first two
were 3.8 MB of local tool and design artefacts that `git add -A` would have committed.

## 3. Verified

| Area | Result |
|---|---|
| Tracked databases, backups, credentials | none (`git ls-files` clean) |
| `.env` | ignored; only `.env.example` is tracked and it holds no key |
| Build artifacts | `.next`, `node_modules`, `*.tsbuildinfo`, `__pycache__` all ignored |
| Backend image contents | `.dockerignore` excludes `.env`, `var`, `data`, `frontend`, `tests`; keeps `scripts`, which `schedule` imports |
| Fly health check | `/healthz` exists and returns 200/503; the same path is in `fly.toml` and in the Docker `HEALTHCHECK` |
| Frontend API config | `API_BASE_URL`, server-side only, read in `lib/api.ts`; not a `NEXT_PUBLIC_` variable |
| CORS | `CORS_ALLOW_ORIGINS`, default local origins, `GET` only, set as a Fly secret |
| Persistence | `/data` volume, `DB_PATH=/data/rigzy.db`, WAL files beside it; one Machine enforced |
| Migrations | `init_db` runs in every job and every cycle; `--status` and `--check` available in the image |
| Backups | daily, verified, `.partial` rename, 7 kept in `/data/backups` |
| Frontend production build | passes; no runtime API URL in the browser bundle |

## 4. Checks run

| Check | Result |
|---|---|
| Backend tests | **539 passed**, 1 deprecation warning |
| Schema validator | `ALL DDL AND INVARIANTS OK` |
| Frontend typecheck | exit 0 |
| Frontend production build | exit 0 |
| `sh -n backend/start.sh` | ok |
| `fly.toml` parse | ok, one process group, health path `/healthz` |

## 5. Blockers and risks before deployment

| # | Item | Severity | Action |
|---|---|---|---|
| 1 | **The Docker image was not built here.** The Docker CLI is installed but no daemon is reachable (`127.0.0.1:2375` refused), so `docker build` cannot run on this machine. | medium | Build once in CI or on any machine with Docker, or rely on `fly deploy` (Fly builds the image). Expected to build: base `python:3.12-slim`, pinned requirements, `COPY backend`, `USER rigzy`. |
| 2 | **CoinGecko key expires 2026-12-31**, 17 days after this report. | high | Renew the Analyst key before the event, then `fly secrets set COINGECKO_API_KEY=...`. |
| 3 | Volume ownership for uid 10001 was not proven on Fly. Docs say Fly chowns the mount point to the image user, and the image chowns `/data` and `/data/backups`. | low | After the first deploy, `fly ssh console -C "ls -la /data"`; if `root:root`, `chown -R 10001:10001 /data`. |
| 4 | First deploy on an empty volume: `/healthz` is 503 until the scheduler creates the database. | low | 15 s grace normally covers it. If the deploy fails, `fly ssh console -C "python -m backend.db.migrate"` then `fly machines restart`. |
| 5 | `flyctl` is not installed on this machine, so no Fly command was executed. | low | The runbook holds the exact commands; verify with `fly version`. |
| 6 | `NEXT_PUBLIC_SITE_URL` is declared in `frontend/.env.example` but read by no code. | info | Leave unset, or remove the line from the example. No functional effect. |
| 7 | `pytest` ships in the runtime image through `requirements.txt`. | info | Cosmetic size only (~10 MB). Splitting requirements is optional. |
| 8 | There is no CI pipeline. Every check in §4 is run by hand. | info | Acceptable for the event; note it. |

No open blocker stops the deploy itself once Fly and Vercel credentials exist.

## 6. Proposed commit (not made)

```
Harden the Fly deployment and ignore local tool artefacts

One Fly Machine now runs the API and the scheduler together, because a volume attaches to a
single Machine and two process groups could not share it. Also ignore local design artefacts.
```

Files:

* modified: `.gitignore`, `backend/Dockerfile`, `fly.toml`, `backend/api/deps.py`,
  `backend/api/schemas.py`, `backend/app.py`, `backend/db/repo.py`, `backend/jobs/schedule.py`,
  `backend/tests/test_api.py`, `backend/tests/test_schedule.py`,
  `research/P6_PRODUCTION_READINESS.md`
* new: `backend/start.sh`, `research/P7_LIVE_RUN_REPORT.md`, `research/P8_INGESTION_EFFICIENCY.md`,
  `research/P9_LIVE_RUN_REPORT.md`, `research/P11_FINAL_QA_REPORT.md`,
  `research/P12_DEPLOYMENT_RUNBOOK.md`, `research/P12_RELEASE_READINESS.md`

Nothing is staged, committed or pushed.
