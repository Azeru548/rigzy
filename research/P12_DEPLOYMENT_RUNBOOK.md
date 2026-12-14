# P12 — Deployment Runbook

Rigzy ships as two services:

| Service | Platform | What runs |
|---|---|---|
| `rigzy-api` | Fly.io, one Machine, one volume | read API (`backend.app`) **and** ingestion scheduler (`backend.jobs.schedule`) in one container |
| `rigzy-web` | Vercel | Next.js frontend, server components only |

The API is read-only. The scheduler writes the SQLite file. The frontend never calls the API from
the browser; every fetch happens in a server component.

---

## 1. Prerequisites

| Tool | Version used here | Purpose |
|---|---|---|
| `flyctl` | 0.3.x or newer | backend deploys, secrets, volume, SSH |
| `docker` | 29.x | building the backend image (verified locally) |
| `vercel` CLI, or the Vercel dashboard | any | frontend deploys |
| Python 3.12 | matches the image | local checks only |

Accounts: a Fly.io account with billing enabled (the volume and one shared-cpu-1x Machine) and a
Vercel account. No other service is needed.

## 2. Environment variables and secrets

### Backend (Fly)

| Name | Where | Required | Value |
|---|---|---|---|
| `COINGECKO_API_KEY` | `fly secrets set` | yes | CoinGecko Onchain Analyst key. **Expires 2026-12-31** — this is 17 days after P12. |
| `CORS_ALLOW_ORIGINS` | `fly secrets set` | yes | the final frontend origin, exactly, e.g. `https://rigzy.vercel.app`. Comma separate more origins. |
| `DB_PATH` | `[env]` in `fly.toml` | yes | `/data/rigzy.db` |
| `BACKUP_DIR` | `[env]` in `fly.toml` | no | `/data/backups` (the default in `backend/start.sh`) |
| `CG_BASE_URL` | optional env | no | default `https://pro-api.coingecko.com/api/v3/onchain` |
| `BUDGET_HOUR_CAP` / `BUDGET_DAY_CAP` | optional env | no | defaults 1200 / 12000 |

Never put the key or the origin list in `fly.toml`, in `.env.example`, or in a commit.

### Frontend (Vercel)

| Name | Scope | Required | Value |
|---|---|---|---|
| `API_BASE_URL` | server-side (not `NEXT_PUBLIC_`) | yes | `https://rigzy-api.fly.dev`, or the custom API domain |
| `NEXT_PUBLIC_SITE_URL` | public | no | the site origin. Declared in `frontend/.env.example`, **not read by any code today**; safe to leave unset. |

`API_BASE_URL` is read on the server only. It must not be a `NEXT_PUBLIC_` variable, or the API URL
becomes public browser configuration.

## 3. Backend deployment (Fly.io)

Run from the repository root. `fly.toml` is already configured; do not add a `[processes]` section
(see §7).

```bash
# 1. once: create the app (skip if it exists)
fly apps create rigzy-api

# 2. once: create the volume in the primary region
fly volumes create rigzy_data --size 1 --region iad

# 3. secrets (never committed)
fly secrets set COINGECKO_API_KEY=... CORS_ALLOW_ORIGINS=https://<frontend-domain>

# 4. deploy one Machine, not two
fly deploy --ha=false

# 5. watch it come up
fly logs
fly status
```

The first deploy starts both processes from `backend/start.sh`:

1. the API on `0.0.0.0:8000`,
2. the scheduler loop, which calls `init_db` on its first cycle and therefore **creates and
   migrates** `/data/rigzy.db`,
3. a daily verified backup into `/data/backups` (7 kept).

### First-deploy checks

```bash
fly ssh console -C "ls -la /data /data/backups"
fly ssh console -C "python -m backend.db.migrate --status"
fly ssh console -C "python -m backend.db.migrate --check"
curl -fsS https://rigzy-api.fly.dev/health        # 200, status "live"
curl -fsS https://rigzy-api.fly.dev/healthz       # 200, the Fly health-check path
```

`/healthz` returns 503 until the database file exists. The scheduler creates it within a second or
two, inside the 15 s grace period. If the deploy times out on health checks, run
`fly ssh console -C "python -m backend.db.migrate"` and `fly machines restart`.

### Optional: seed before the demo

The scheduler fills the database by itself, but a demo wants data on day one:

```bash
fly ssh console -C "python -m backend.jobs.schedule --db /data/rigzy.db --once --report /data/cycle.json"
```

That is one full cycle: discover → resolve → observe → cohort. It spends API credits. There is no
`--dry-run` cost, so use `--dry-run` first if you only want to see what is due.

## 4. Frontend deployment (Vercel)

Deploy the `frontend` directory as its own project (root directory `frontend`, framework preset
Next.js, build `npm run build`, output `.next`).

```bash
cd frontend
vercel link                     # once
vercel env add API_BASE_URL production   # https://rigzy-api.fly.dev
vercel --prod
```

Or in the dashboard: **Settings → Environment Variables → `API_BASE_URL` = `https://rigzy-api.fly.dev`**
for Production (and Preview), then redeploy. Environment variables are read at build and run time,
so a change needs a new deployment.

After the frontend has its final domain, set CORS to that exact origin and restart the API:

```bash
fly secrets set CORS_ALLOW_ORIGINS=https://<frontend-domain>
```

`fly secrets set` rolls the Machine. CORS matters for direct API calls and preflight; the Next.js
server is not subject to CORS, so the site keeps working even if this is wrong — but a wrong value
is still a misconfiguration.

### Custom DNS

API:

```bash
fly certs add api.<your-domain>
# then add the A/AAAA or CNAME records fly certs show prints
fly certs show api.<your-domain>
```

Frontend: **Vercel → Project → Settings → Domains → Add**, then add the CNAME or A records Vercel
shows.

After DNS resolves, update both sides so they agree:

```bash
fly secrets set CORS_ALLOW_ORIGINS=https://<final-frontend-domain>
cd frontend && vercel env rm API_BASE_URL production && vercel env add API_BASE_URL production
vercel --prod
```

## 5. Persistent storage

| Path | Contents | Must survive |
|---|---|---|
| `/data/rigzy.db` | the whole product: tokens, pools, candles, metrics, cohort snapshots | yes |
| `/data/rigzy.db-wal`, `-shm` | SQLite WAL | yes, they are part of the database |
| `/data/backups/rigzy-YYYYMMDD.db` | one verified backup per UTC day, 7 kept | optional but recommended |

Rules:

* **One Machine only.** A Fly volume attaches to one Machine. `max_machines_running = 1` and
  `fly deploy --ha=false` keep it that way. Never `fly scale count 2`.
* **Never delete the volume.** `fly volumes destroy` is unrecoverable.
* The image runs as uid 10001 (`rigzy`). Fly chowns the volume mount point to the image's user, and
  the image creates `/data/backups` and chowns it before dropping privileges. Confirm with
  `fly ssh console -C "ls -la /data"` on the first deploy; if the directory is `root:root`, run
  `fly ssh console -C "chown -R 10001:10001 /data"` once.
* Disk is 1 GB. Candles for a few hundred tokens are megabytes, not gigabytes, but check
  `fly ssh console -C "df -h /data"` before a long event.

## 6. Migrations

* Migrations are versioned in `backend/db/migrations.py` and applied by `init_db`, which every job
  and every scheduler cycle calls. There is no separate migration step to forget.
* Manual check: `fly ssh console -C "python -m backend.db.migrate --status"` and `--check`.
* A database **newer** than the code is refused, not downgraded. Deploy code before using a schema
  that writes new columns.
* A migration runs in one `BEGIN IMMEDIATE` transaction; a failure leaves the previous version
  intact.

## 7. Why one container runs two processes

A Fly volume can attach to exactly one Machine, and each `[processes]` entry runs in its own
Machine. The previous `fly.toml` declared `api` and `scheduler` as two process groups with one
`[mounts]` block; on Fly that fails with `Process group 'scheduler' needs volumes with name
'rigzy_data'` (or `not enough volumes named rigzy_data (1) to run 2 processes`), because the second
Machine cannot mount a volume already attached to the first.

`backend/start.sh` runs both processes in the one container:

* if the **API** exits, the container exits and Fly restarts the Machine,
* if the **scheduler** exits, it is restarted after 60 s and the API keeps serving stored data.

## 8. Backup and restore

Backups are written by the scheduler once per UTC day, verified after writing, and pruned to 7.

```bash
# list and download
fly ssh console -C "ls -la /data/backups"
fly sftp get /data/backups/rigzy-20261214.db ./rigzy-20261214.db

# verify the copy locally
python -m backend.db.migrate --db ./rigzy-20261214.db --check
```

Restore on Fly:

```bash
# 1. stop the scheduler and API by pausing the Machine
fly machines list
fly machines stop <machine-id>

# 2. upload the backup next to the live file
fly sftp shell
#   put ./rigzy-20261214.db /data/rigzy.db.restore
#   exit

# 3. on the Machine (fly ssh console), keep the damaged file, swap in the backup
mv /data/rigzy.db /data/rigzy.db.damaged-$(date +%Y%m%d%H%M)
rm -f /data/rigzy.db-wal /data/rigzy.db-shm
mv /data/rigzy.db.restore /data/rigzy.db
python -m backend.db.migrate --db /data/rigzy.db --check

# 4. start again
fly machines start <machine-id>
```

Restoring loses every observation after the backup instant. That is expected; the next cycles
resume from the stored state.

## 9. Post-deployment verification

Run these after every deploy, in this order.

```bash
# liveness and the Fly health path
curl -fsS https://rigzy-api.fly.dev/health
curl -fsS https://rigzy-api.fly.dev/healthz

# ingestion freshness (200 healthy/degraded, 503 stale/failing)
curl -s -o /dev/null -w "%{http_code}\n" https://rigzy-api.fly.dev/health/ingestion

# a real token, then the same page through the frontend
curl -fsS https://rigzy-api.fly.dev/api/tokens/<mint> | head -c 300
curl -fsS https://<frontend-domain>/token/<mint> -o /dev/null -w "%{http_code}\n"

# invalid and unknown mints keep their error contract
curl -s -o /dev/null -w "%{http_code}\n" https://rigzy-api.fly.dev/api/tokens/not-a-mint        # 422
curl -s -o /dev/null -w "%{http_code}\n" https://rigzy-api.fly.dev/api/tokens/So11111111111111111111111111111111111111112  # 404

# parallel load must not return 500 (the P11 thread bug)
for i in $(seq 1 10); do curl -s -o /dev/null -w "%{http_code} " https://rigzy-api.fly.dev/api/tokens/<mint> & done; wait; echo

# no key, no path, no ledger in any response
curl -s https://rigzy-api.fly.dev/api/tokens/<mint> | grep -Ei "coingecko|api_key|rigzy.db" || echo "clean"
```

Dashboard checks:

* `fly status` — one Machine, `started`, passing health checks.
* `fly logs` — `scheduler_started`, then one `cycle_estimate` line per cycle, no repeated
  `scheduler exited` messages.
* `fly ssh console -C "ls -la /data"` — database present and owned by uid 10001.
* Vercel deployment log — build ok, no missing `API_BASE_URL`.

## 10. Rollback

```bash
fly releases                        # find the previous version
fly deploy --image registry.fly.io/rigzy-api:<previous-version>
```

A rollback must not go back to a schema older than the data. If the newer code migrated the
database, restore the matching backup as in §8 instead.

Frontend: **Vercel → Deployments → previous → Promote to Production**. No state is involved.

## 11. Operational limits to state in the demo

* One Machine, one region (`iad`). If it restarts, the site is down for a few seconds.
* Data is refreshed by the scheduler every 30–60 minutes per stage; the page shows a "not current"
  banner when the last observe run is older than two hours.
* The CoinGecko key expires **2026-12-31**. Without a valid key the scheduler stops ingesting; the
  API keeps serving what is already stored.
* The budget caps are call counts, not currency. 1,200/hour and 12,000/day.
* No authentication, no user data, no writes from the API.

## 12. Exact command summary

```bash
# backend
fly apps create rigzy-api
fly volumes create rigzy_data --size 1 --region iad
fly secrets set COINGECKO_API_KEY=... CORS_ALLOW_ORIGINS=https://<frontend-domain>
fly deploy --ha=false
fly logs && fly status
fly ssh console -C "python -m backend.db.migrate --check"

# frontend
cd frontend
vercel link
vercel env add API_BASE_URL production     # https://rigzy-api.fly.dev
vercel --prod

# after the frontend domain is known
fly secrets set CORS_ALLOW_ORIGINS=https://<frontend-domain>
```
