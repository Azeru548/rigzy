# Rigzy

**Live app:** https://rigzy.vercel.app
**Sample report:** https://rigzy.vercel.app/token/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 (BONK)

![Homepage with the live BONK preview](docs/screenshots/home-bonk-preview.png)

Rigzy measures how a Solana token performed after its launch. It finds the token's
earliest launch pool, reads price and volume candles from the launch hour, then
compares the result with other launches at the same age. If a value cannot be
measured, the page shows the reason. It never shows zero in place of a missing value.

Rigzy is read-only. It does not ask for a wallet. It does not trade. It does not sign
anything.

## Run it locally in five minutes

You need Python 3.11 or newer, Node.js 18 or newer, and a CoinGecko API key.

```bash
# 1. Backend dependencies and database
python -m venv .venv
./.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# .venv/bin/python -m pip install -r requirements.txt        # macOS/Linux
cp .env.example .env                                         # then set COINGECKO_API_KEY in .env
./.venv/Scripts/python -m backend.db.migrate                 # creates var/rigzy.db

# 2. Collect data and start the API (terminal 1)
set -a; . ./.env; set +a                                     # macOS/Linux only
./.venv/Scripts/python -m backend.jobs.schedule --db var/rigzy.db
# or, on a second machine, run the API only:
./.venv/Scripts/python -m backend.app --db var/rigzy.db --port 8000

# 3. Frontend (terminal 2)
cd frontend
npm install
cp .env.example .env.local                                   # API_BASE_URL=http://127.0.0.1:8000
npm run dev
```

Open http://127.0.0.1:3000. Search any Solana mint, or open the BONK sample report
above. If the mint is new, Rigzy finds its pools on demand and measures it. That first
lookup takes a little longer.

Without a CoinGecko key the API starts but collection stops with a clear error. The
frontend still opens. A token with no stored data shows "not observed", not sample data.

Checks that need no key:

```bash
./.venv/Scripts/python -m pytest backend/tests -q
cd frontend && npm run typecheck && npm run build
```

## How CoinGecko API is used

Rigzy uses the CoinGecko **onchain** API (`https://pro-api.coingecko.com/api/v3/onchain`,
Analyst plan). The key stays on the server. The browser never calls CoinGecko.

The code allows only these paths. `backend/sources/endpoints.py` is the only file with
source path literals, and a test fails if another path appears in `backend/`.

| CoinGecko input | What Rigzy does with it |
|---|---|
| `networks/solana/new_pools`, `pools/megafilter`, `networks/solana/trending_pools` | **Discovery.** The `discover` job pages these feeds, validates each pool record, drops major-pair pools, and stores candidate launch pools. |
| `networks/solana/tokens/{mint}/pools` | **Launch-pool lookup.** The `resolve` job lists every pool for a mint and picks the launch pool: the earliest created pool. A tie goes to the higher 24-hour volume, then to the smaller pool address. |
| `networks/solana/tokens/{mint}/ohlcv/hour` and `networks/solana/pools/{address}/ohlcv/{hour,day}` | **OHLCV candles.** The `observe` job stores hourly token candles, hourly launch-pool candles, and daily launch-pool candles. |

### What comes from the API, and what Rigzy calculates

**From CoinGecko:** pool addresses, pool creation times, DEX names, base and quote
tokens, reserve snapshots, and OHLCV candles (open, high, low, close, volume).

**Calculated by Rigzy:** everything else. The launch-pool choice, the launch time, and
all metrics come from Rigzy code (`backend/jobs/canonical.py`, `backend/engine/metrics.py`):

- Price change at 1 hour, 6 hours, 24 hours, and 7 days from the launch-hour open.
  The entry candle must be the exact launch-hour candle. A later first candle is a
  gap, not a substitute entry price.
- Volume decay (day 7 volume divided by day 1 volume), quiet hours in the first
  24 hours, first-day range, hourly volatility, biggest fall from a peak, and time
  to the highest close.
- Token-vs-pool price agreement. If the two series disagree by more than 1%, price
  metrics use the launch-pool series and the page says so.

**Age-matched benchmarks.** Rigzy groups launches by launch day, DEX, and quote asset.
It ranks a token only against peers with a measured value, and only when at least
20 such peers exist. If the group is too small, the comparison widens in a fixed
order and the page prints the level used. Below 20 peers it shows the counts and no
rank. These comparisons are frozen hourly snapshots, so a later token never changes
an older result.

Every metric carries a status: measured, gap, not yet elapsed, insufficient window,
or unavailable. A missing candle stays a gap. Rigzy never fills it with a neighbour,
a zero, or an estimate.

Data credit shown in the app: **Powered by Coingecko API**
(https://www.coingecko.com/en/api). The same credit sits beside the homepage preview
and on every token report.

## How Solana is used

A **mint** is the token's identity on Solana. Rigzy uses the mint to find the token
and to read its pools. It never uses a symbol as identity: two tokens can share a
symbol, but a mint is unique.

The underlying data is from **Solana DEX pools**. A token can trade on many pools that
open at different times. Rigzy keeps them separate. Core metrics use only the earliest
launch pool, measured from its creation hour. Cross-pool activity is a separate view
and is never mixed into a single-pool metric.

**Read-only, no wallet required.** Rigzy reads public pool and candle data. It holds no
keys for user funds, signs no transactions, and places no trades. Paste a mint address
and the report loads, or Rigzy collects it on demand.

## Screenshots

![Homepage with the live BONK preview](docs/screenshots/home-bonk-preview.png)

![BONK token report, launch overview](docs/screenshots/token-report-bonk.png)

![BONK report, historical benchmark with unavailable horizons](docs/screenshots/token-report-benchmark.png)

![Unmeasured metrics keep their reason, never a zero](docs/screenshots/token-report-unavailable.png)

## What was built from 1 December 2026

Rigzy predates this event. Git history starts on 2026-12-08. The feature built from
1 December 2026 onward, as a separate layer on the earlier research, is the working
product: discovery and launch-pool selection, candle observation and the metric
engine, age-matched cohort benchmarks with frozen snapshots, the read-only API and
Next.js frontend, on-demand discovery for any mint, and the production scheduler.

Key commits: `ba31bae` discovery job (2026-12-08), `259b757` launch-pool selection
(2026-12-08), `2138954` observation and metrics (2026-12-09), `6a301df` cohort
benchmarks (2026-12-10), `7e096a8` API and frontend (2026-12-10), `d21f753` on-demand
discovery (2026-12-14), `0ee4d76` launch-hour entry rule and stale-metric recovery
(2026-12-15). Nothing about eligibility is claimed here. The listing terms decide that.


Solana token-launch intelligence. This repository contains the Phase 0/1/2 research
deliverables, the **M0 database foundation**, the **M1 CoinGecko client**, the **M2 discovery
job**, the **M3 resolution job**, the **M5 observation job with its metric engine**, the **M6
cohort engine with its benchmark snapshots**, the **M7 read API with its Next.js frontend** and the
**M8 scheduler, deployment configuration and backups**. Wallets, trading and predictions are out of
scope.

## Status

| Milestone | Scope | State |
|---|---|---|
| Phase 0 | Data feasibility | complete (`research/PHASE_0_DATA_FEASIBILITY.md`) |
| Phase 1 | Cohort validation | complete (`research/PHASE_1_COHORT_VALIDATION.md`) |
| Phase 2 | MVP spec, data model, architecture | complete (`research/PHASE_2_*.md`) |
| M0 | SQLite schema + migration foundation | complete |
| M1 | CoinGecko client: throttle, retries, ledger, cache | complete |
| M2 | `discover` job: new_pools/megafilter/trending, pool upsert, age + major-pair classification | complete |
| M3 | `resolve` job: `tokens/{mint}/pools` expansion, canonical launch pool, sibling/expansion relations | complete |
| M5 | `observe` job + metric engine: candle acquisition, price change, volume decay, inactivity | complete |
| M6 | `cohort_snapshot` job + cohort engine: cells, widening ladder, percentile, frozen snapshots | complete |
| **M7** | **read-only FastAPI API + Next.js frontend: search, analysis, cohort comparison** | **complete** |
| M4 | read API layer — delivered inside M7 | complete |
| **M8** | **scheduler, deployment config, backups, health split, soak** | **complete** — deployment files ready; the live deploy is blocked on Fly.io and Vercel credentials (see *M8 verification*) |

M2 stores raw pool records and the launched mint's first-seen creation time; it does not decide
the canonical pool (`relation` stays `unknown` until M3), fetch candles or expose a route.

## Layout

```
backend/
  app.py                 M7 FastAPI app: routes, CORS, error shape, /health
  api/
    deps.py              per-request read-only connection (PRAGMA query_only)
    errors.py            one error body for every failure
    routes_tokens.py     token detail, metrics and benchmarks routes
    schemas.py           typed response models (pydantic)
  config.py              DB path, pragmas, client defaults
  db/
    repo.py              every SQL statement the API runs
    schema.sql           migration 0001: 11 tables, 11 indexes, 3 views
    migration_0002_cohort_snapshot.sql   migration 0002: cohort_snapshot (M6)
    connect.py           connection factory (foreign_keys, WAL, synchronous, busy_timeout)
    migrations.py        versioned runner, statement splitter, ledger guards
    migrate.py           CLI: initialize / --status / --check
    invariants.py        the data-model §6 assertions SQLite cannot express
  sources/
    endpoints.py         the only module with source path literals (the allowlist)
    client.py            transport, throttle, retries, ledger, http_cache, single flight
    coingecko.py         typed wrappers: feeds, token pools, pool detail, OHLCV
    errors.py            failure vocabulary + credential redaction
  jobs/
    pool_records.py      M2 feed parsing, validation, majors, structural classification
    discover.py          M2 discovery job + CLI (pagination, upserts, run record, report)
    canonical.py         M3 canonical-pool rule (pure: earliest, volume tie, address tie)
    resolve.py           M3 resolution job + CLI (expansion, relations, reconciliation)
    observe.py           M5 observation job + CLI (three series per token, metrics, flags)
    cohort_snapshot.py   M6 cohort job + CLI (cells, per-subject snapshots, run report)
    runlog.py            shared transactions, run-id claiming, flags, ledger totals
  engine/
    metrics.py           M5 metric engine (pure functions: §7.2, §7.3, §7.4, §7.6)
    cohorts.py           M6 cohort engine (pure: §6.1 keys, ladder, percentile, quantiles)
  tests/                 pytest suite (schema, migrations, client, cache, budget,
                         discovery, resolution, metrics, observation, cohorts, snapshots, api)
frontend/                Next.js App Router (TypeScript, strict, CSS modules)
  app/page.tsx           landing and mint search
  app/token/[mint]/      analysis page, loading and error states
  components/            SearchForm, MetricTile, StatusBadge, CohortPanel
  lib/api.ts             typed client, one function per endpoint
  lib/format.ts          age, timestamps, mint validation, range position
samples/                 sanitized run reports kept as evidence
scripts/                 Phase 0/1/2 research harnesses
pytest.ini
requirements.txt
```

## Setup

```bash
python -m venv .venv
./.venv/Scripts/python -m pip install -r requirements.txt   # .venv/bin/python on macOS/Linux
cp .env.example .env        # then fill in COINGECKO_API_KEY locally
```

## Initialize the database

```bash
python -m backend.db.migrate                      # creates var/rigzy.db
python -m backend.db.migrate --db path/to.db      # explicit location
DB_PATH=/data/rigzy.db python -m backend.db.migrate
```

Initialization is idempotent: the runner applies only migrations whose version is absent from
`schema_migration`. From application code:

```python
from backend.db import init_db
conn = init_db("/data/rigzy.db")   # migrated, foreign keys on, ready to use
```

## Inspect and validate

```bash
python -m backend.db.migrate --status    # version, journal mode, object counts, ledger (read-only)
python -m backend.db.migrate --check     # migrate, then run the invariant checks (exit 1 on violation)
python scripts/phase2_validate_schema.py # execute the DDL as written in research/PHASE_2_DATA_MODEL.md
```

`--check` looks at *data* invariants; the validator proves the *documented* DDL is executable
and that its CHECK constraints reject bad rows. `backend/tests/test_schema.py` additionally
compares the production schema with the research document object by object.

## Tests

```bash
./.venv/Scripts/python -m pytest          # .venv/bin/python -m pytest on macOS/Linux
```

No network access and no API key are needed: the client suite runs the real client against
`httpx.MockTransport`, with a fake clock and a recording sleeper, so throttling, retries,
budget refusal, cache TTLs and single flight are all exercised deterministically.

## Migration rules

* `schema.sql` is migration 1 (`initial_schema`) and is never edited once released.
* A new migration is a new SQL file plus an entry in `load_migrations()` with the next
  version number, applied in one `BEGIN IMMEDIATE` transaction.
* Each applied version is recorded in `schema_migration(version, name, applied_at)` and
  mirrored into `PRAGMA user_version`.
* The runner refuses to run when: the database is newer than the code, the ledger has gaps,
  an applied migration's recorded name no longer matches, or the file contains tables but no
  ledger (i.e. it was not created by this migrator).

## Connection settings

Applied by `backend.db.connect` to every connection, because SQLite's defaults are wrong for
this schema:

| Pragma | Value | Why |
|---|---|---|
| `foreign_keys` | `ON` | Off by default; without it every `REFERENCES` and `ON DELETE CASCADE` is inert |
| `journal_mode` | `WAL` | one writer with concurrent readers |
| `synchronous` | `NORMAL` | durable across process crashes in WAL mode |
| `busy_timeout` | `5000` | a writer waits instead of failing with "database is locked" |

`connect(..., check_same_thread=False)` is for the client's worker threads, which share one
connection; every write there is serialized by the client's own lock.

## CoinGecko client (M1)

```python
from backend.config import db_path
from backend.db import init_db
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import CoinGeckoOnchain

conn = init_db(db_path())
with CoinGeckoClient(ClientConfig.from_env(), conn) as client:
    onchain = CoinGeckoOnchain(client)
    page = onchain.new_pools(page=1)             # feed list, cached 120s
    series = onchain.pool_ohlcv(pool, "hour")    # immutable once every bucket is closed
    print(series.candles[-1].close)
```

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `COINGECKO_API_KEY` | — (required) | Analyst key, sent only as the `x-cg-pro-api-key` header |
| `CG_BASE_URL` | `https://pro-api.coingecko.com/api/v3/onchain` | documented Onchain base URL |
| `DB_PATH` | `var/rigzy.db` | ledger and cache live in the same database |
| `BUDGET_HOUR_CAP` | `1200` | application-level hourly call cap |
| `BUDGET_DAY_CAP` | `12000` | application-level daily call cap |
| `CG_WORKERS` | `8` | worker semaphore (optional override) |
| `CG_RATE_LIMIT` | `2.5` | requests per second (optional override) |

`ClientConfig.from_env()` raises `MissingApiKey` when the key is absent, so a misconfigured
process fails at startup instead of making unauthenticated calls.

### Behaviour

| Concern | Implementation |
|---|---|
| Concurrency | 8 workers (`BoundedSemaphore`), shared with `httpx.Limits(max_connections=8)` |
| Rate | shared token bucket, 2.5 rps, **burst 1**; every retry attempt and the 429 cooldown use the same bucket |
| Timeouts | connect 5 s, read 20 s (also write/pool 5 s) |
| 429 | `Retry-After` honoured (seconds or HTTP-date), else 2/4/8 s; 3 attempts; shared cooldown pauses all workers |
| 5xx / timeout | 2/5/15 s, 3 attempts, 25% jitter |
| 4xx | never retried; 401/403 raise `AuthError` |
| Malformed body | `MalformedResponse`; the cached copy is dropped so it cannot poison the TTL |
| Ledger | one `api_request` row per attempt: endpoint, path, status, latency, attempt, timestamp, cache flag, `credits_assumed` |
| Budget | `count(*)` over non-cache `api_request` rows; refuses to send (fails closed) at the cap |
| Cache | `http_cache`, keyed `sha256(endpoint|path|sorted query)`, single-flight per key |

### Cache TTLs (architecture §5.3)

| Response | `immutable` | TTL |
|---|---|---|
| OHLCV where every bucket is closed | 1 | never expires, never overwritten |
| OHLCV containing the current bucket | 0 | 60 s |
| `new_pools`, `pools`, `trending_pools`, `megafilter` | 0 | 120 s |
| `tokens/{mint}/pools` | 0 | 6 h |
| errors, empty series, `pool_detail` | — | not cached |

`pool_detail` has no TTL rule in the architecture document, so it is always fetched; that
costs one call per resolution and is deliberately not invented here.

### Endpoints (the complete allowlist)

`new_pools`, `pools`, `trending_pools`, `megafilter` (`pools/megafilter`),
`token_pools`, `pool_detail`, `token_ohlcv` (hour/day), `pool_ohlcv` (hour/day).

Query parameters are the ones the Phase 0/1 harnesses sent, unchanged: page + `include` for
lists, `networks`/`sort`/`page`/`include` for megafilter, and
`aggregate=1`/`limit`/`currency=usd`/`token`/`before_timestamp`/`include_empty_intervals=true`
for OHLCV. `backend/tests/test_endpoints.py` fails if another path literal appears anywhere
in `backend/`, and rejects `minute`/`second` granularities.

### Verifying the client without spending credits

```bash
./.venv/Scripts/python -m pytest backend/tests/test_client.py backend/tests/test_cache.py \
    backend/tests/test_budget.py backend/tests/test_endpoints.py
```

Then, with a key present, one real call is enough to prove the wiring:

```bash
set -a; . ./.env; set +a
./.venv/Scripts/python -c "from backend.db import init_db; from backend.config import db_path; \
from backend.sources.client import ClientConfig, CoinGeckoClient; from backend.sources.coingecko import CoinGeckoOnchain; \
c = CoinGeckoClient(ClientConfig.from_env(), init_db(db_path())); \
print(len(CoinGeckoOnchain(c).new_pools().items), 'pools'); c.close()"
```

Check `api_request` afterwards: one row, `http_status=200`, `credits_assumed=1`. The column is
an assumption (1 credit per call), not billing data — there is no usage header on this API.

### Burst policy

One token bucket serves the whole client (`2.5 rps`, **`burst=1`**), and a
`threading.BoundedSemaphore(8)` caps in-flight requests. Burst 1 means the bucket holds at most
one token: a cold start may send one request immediately, and every later request waits a full
`1 / 2.5 = 400 ms`, no matter how many of the eight workers are waiting. The earlier burst of 10
allowed a cold pool of workers to emit ten back-to-back calls before the rate applied — a burst
the source's per-minute limit punishes and the ledger would not show as a burst.

Retries and cooldowns share that bucket rather than creating their own timers: every attempt
calls `acquire()` before going to the wire, and a 429 calls `pause()`, which sets `not_before`
on the one bucket every worker reads. A 429 therefore holds the whole worker pool, not one
thread. `backend/tests/test_rate_limit.py` proves the ceiling deterministically with a virtual
clock (consecutive grants across 8 threads are at least one interval apart) and pins the worker
semaphore at 8. The bucket also tolerates float refill (a bucket at `0.9999999999999999`
tokens would otherwise sleep ~1e-17 s and spin), which the test suite exercises.

### Live verification (2026-12-08, M1 hardening)

`scripts/live_smoke.py` made the three smallest real calls, all through the normal client, so
the bucket, the 1,200/h and 12,000/day caps, the ledger and the cache rules all applied. Pool
and mint are the Phase 1 evidence addresses. Result: **3 calls, HTTP 200, exit 0**.

| Call | Confirmed path | Status | Latency | Parsed result |
|---|---|---|---|---|
| `new_pools` | `networks/solana/new_pools` | 200 | 1,103 ms | 20 items, every one with `attributes.address` |
| `pool_detail` | `networks/solana/pools/6QBZTrQjWFe5o57yVivdHbjizXoWRV4pw5nZ9iCSgBby` | 200 | 512 ms | 18 attributes; `pool_created_at=2026-12-04T05:32:38Z`; `volume_usd`/`transactions` windows `m5,m15,m30,h1,h6,h24` |
| `token_ohlcv` | `networks/solana/tokens/4nudep46jxo3zfFX17dtVGDSrw2PGGHuVioxXLbypump/ohlcv/hour` | 200 | 522 ms | 103 candles, `2026-12-04T05:00Z` → `2026-12-08T11:00Z`, sorted, last close `0.00015427` |

Ledger: exactly three `api_request` rows, all `cache_hit=0`, `credits_assumed=1`, `attempt=1`,
`http_status=200`, `error=NULL` — no retries were needed, so 3 of the 1,200 hourly cap were
spent. The key was absent from the console report, every ledger/cache column and the SQLite
database file (`-wal`/`-shm` included). The script re-runs with `set -a; . ./.env; set +a`
then `python scripts/live_smoke.py`, and writes `var/live_m1_smoke_report.json`.

What the live run confirmed about structure:

* `new_pools` returns `{"data": [...], "meta": {}}` — the meta object is empty, so pagination
  is by `page` alone; 20 rows is the page size, not a pool count.
* `pool_detail` returns `data.attributes` with the same 18 keys as Phase 0's
  `sample_pool_detail.json`. `include=base_token,quote_token,dex` side-loads the tokens under
  the top-level `included` array and links them from `data.relationships`; those are **not**
  attributes. `CoinGeckoOnchain.pool_detail` returns attributes only, so it deliberately does
  not expose base/quote mint — M2 must read them from the list feed's relationships.
* `token_ohlcv` returns `data.attributes.ohlcv_list` as `[ts, o, h, l, c, v]`, newest-first on
  the wire and sorted by the parser; `include_empty_intervals=true` rows are preserved as
  returned (the metric layer decides what an empty bucket means).

**Credits.** `credits_assumed` is an application assumption used for budgeting: one credit per
non-cache attempt, zero for a cache hit. This API returns no usage or billing header
(`data/phase2/prebuild/limits_headers.json` recorded an empty `usage_headers`), and the live
smoke test did not read any. Actual billing is reconcilable only in the CoinGecko dashboard;
the 1,200/h and 12,000/day caps are call counts, not currency.

## Discovery job (M2)

`backend/jobs/discover.py` pages the verified discovery feeds, validates each record, classifies
it with the Phase 1 structural rules and upserts the result. It writes no candles and no metrics;
canonical-pool resolution is M3, which consumes the `pool.relation='unknown'` rows left here.

```bash
set -a; . ./.env; set +a                                   # COINGECKO_API_KEY
./.venv/Scripts/python -m backend.jobs.discover --db var/rigzy.db
./.venv/Scripts/python -m backend.jobs.discover --pages 1 --dry-run
./.venv/Scripts/python -m backend.jobs.discover --sources new_pools --pages 5 \
    --report var/m2_discovery_report.json
```

| Flag | Default | Meaning |
|---|---|---|
| `--db` | `DB_PATH` or `var/rigzy.db` | target database (migrated on start) |
| `--sources` | `new_pools,megafilter,trending_pools` | which feeds to page |
| `--pages` | `2 / 2 / 1` per source | pages per source |
| `--max-pages` | `20` | hard cap on total page requests in one run |
| `--dry-run` | off | parse, validate and classify without writing token/pool rows |
| `--report` | none | write the sanitized JSON run report (`samples/m2-discovery-sample.json`) |
| `--run-id` | derived | override the deterministic `discover-<window>-<hash8>` id |

Exit codes: **0** success, **3** partial (a page failed, or the budget stopped the run before
its planned pages), **1** failed (no page succeeded, auth error, configuration error). A partial
run keeps everything it already committed.

### What a run does

1. **Pagination** is page-based and bounded. `new_pools` returns `meta: {}` (M1 live run), so
   `meta` is never read: a page shorter than 20 rows ends that source, and `--pages` /
   `--max-pages` bound the rest. Every page goes through the M1 client, so the shared 2.5 rps
   bucket, the 1,200/h and 12,000/day caps, the retries and the ledger all apply.
2. **Parsing** reads `attributes.address`, `attributes.pool_created_at`,
   `attributes.reserve_in_usd`, and the `relationships.base_token` / `quote_token` / `dex`
   references, resolving symbols from the top-level `included` resources. Base/quote/dex are
   *not* in `attributes` — M1's live run confirmed that, and nothing here assumes otherwise.
3. **Classification** uses only the Phase 1 rules (below).
4. **Persistence** is one transaction per page: `token` upserted on `mint`, `pool` on `address`,
   then a per-mint reconciliation that fixes the earliest pool as `candidate` and everything else
   as `duplicate_pool`.
5. **Run record**: one `ingest_run` row (`job='discover'`, outcome, counters) and one
   `api_request` row per attempt, so `v_api_budget` and the run history stay truthful.

### Classification rules (Phase 1 §3–§4)

| Outcome | Rule | Written as |
|---|---|---|
| `candidate` | the non-major leg is the launched mint and the pool is ≤30 days old | `relation='unknown'`, `category='candidate'` |
| `major_asset_pair` | **both** legs are majors/stables (`SOL / USDC`, `USDT / USDC`, `cbBTC / WBTC`) | `relation='excluded'`, token `EXCLUDED` |
| `other_exclusion` | the pool was created more than 30 days ago — an established market | `relation='excluded'` |
| `duplicate_pool` | another pool of the same mint is earlier | `category='duplicate_pool'` |
| unresolved | no launched mint can be determined (missing base token, or a major base with no quote leg) | nothing written; counted and reported with a reason |

Majors are the Phase 1 known-mint table, plus any leg whose side-loaded symbol is a known
major/stable ticker, plus the `USD…` stable prefix. All matching is case-insensitive. The quote-
frequency heuristic (≥3 quote legs) is **computed and reported, not applied**: excluding a real
launch because three other pools quoted it would be a silent discard, which M2 must not do.
Symbols are stored as display strings only — two mints sharing a symbol stay two tokens.

### Idempotency and metadata quality

* A repeat run inside the feed's 120 s cache makes **0 network calls** and 0 new rows.
* On conflict nothing is blanked: `COALESCE` keeps an existing symbol, name, quote mint/symbol,
  reserve snapshot and `created_ts`; a quote class only upgrades from `OTHER`; `pool.dex` only
  improves.
* `token.launch_ts` only ever moves **earlier** and `token.launch_day` is recomputed with it.
* `pool.relation` is never reset to `unknown`: once M3 marks a pool `canonical`/`sibling` it
  stays, and an exclusion only escalates.
* `token.state` is never downgraded (`RESOLVED`/`OBSERVING` survive a re-run). A token whose
  every known pool is excluded becomes `EXCLUDED` with the `discovery_excluded` flag; if an
  eligible pool later appears, the flag is cleared and the state returns to `DISCOVERED`.
* A failed page is rolled back on its own: pages already committed stay, the run is `partial`.

### Live run (2026-12-08 13:00 UTC)

`python -m backend.jobs.discover --db var/m2_discovery.db` with the default 5 pages, through the
real client (bucket, caps, ledger, cache). Full report: `samples/m2-discovery-sample.json`.

| Metric | Value |
|---|---|
| Pages | 5/5 OK (new_pools 2 × 20, megafilter 2 × 20, trending 1 × 20) |
| Records | 100 seen, 100 valid, 0 rejected, 0 unresolved |
| Pools | 60 unique: 46 `candidate`, 13 `other_exclusion`, 1 `duplicate_pool` |
| Tokens | 59 (46 `DISCOVERED`, 13 `EXCLUDED`) |
| Quote class | 56 `SOL`, 1 `STABLE`, 3 `OTHER` |
| DEX | pump-fun 34, pumpswap 18, raydium-launchlab 2, orca 2, meteora-damm-v2 2, raydium 1, meteora 1 |
| API calls | 5, `http_status=200`, `attempt=1`, `cache_hit=0`, `credits_assumed=1` |
| Repeat run | `outcome=ok`, 0 new pools/tokens, 5 cache hits, 0 network calls |

That split matches Phase 1: `trending_pools` is momentum-ranked, so it contributes the 13
established markets, while the creation-sorted feeds contribute the fresh launches.

### M2 limitations (deliberate)

* **No raw-JSON column.** The approved schema stores the fields resolution needs (address, dex,
  base→launched mint, quote mint/symbol/class, `created_ts`, `reserve_in_usd`, `page_index`,
  `first_seen_at`); the feed's quote prices, volume windows and `launchpad_details` have no
  column and are not persisted. Adding one would change the approved schema, so it is reported
  here instead of done.
* **A major pair needs an anchor token.** `pool.mint` is `NOT NULL`, so a `SOL / USDC` pool is
  attached to its base leg's token row as an `EXCLUDED` audit stub. That row's `launch_ts` is the
  oldest pool Rigzy saw, **not** a launch claim, and `state='EXCLUDED'` keeps it out of every
  scored surface.
* **Discovery is not a launch claim.** `token.launch_ts` is the earliest pool *seen*; a token that
  migrated venues can look younger than it is until M3 expands `tokens/{mint}/pools`.
* **`pools` (volume-ranked) is not paged.** It is a list of established markets and the age rule
  would discard most of it for a call better spent on creation-sorted feeds.
* **Duplicate detection is per known pool.** Until M3 resolves the canonical pool, “earliest”
  means earliest among pools Rigzy has stored.

## Resolution job (M3)

`backend/jobs/resolve.py` expands every discovered mint through the verified `token_pools`
endpoint, applies the Phase 1 §4.4 canonical rule and writes the result back. It writes no candles
and no metrics; observation is M5.

```bash
set -a; . ./.env; set +a                                   # COINGECKO_API_KEY
./.venv/Scripts/python -m backend.jobs.resolve             # every mint with unresolved pools
./.venv/Scripts/python -m backend.jobs.resolve --mint <MINT> --mint <MINT>
./.venv/Scripts/python -m backend.jobs.resolve --dry-run --report var/m3.json
```

| Flag | Default | Meaning |
|---|---|---|
| `--db` | `DB_PATH` or `var/rigzy.db` | target database (migrated on start) |
| `--mint` | all | resolve only this mint (repeatable) |
| `--max-pages` | `4` | pages of `tokens/{mint}/pools` (20/page) — 4 is the observed 80-pool floor |
| `--dry-run` | off | fetch and plan without writing any row |
| `--report` | none | write the sanitized JSON run report (`samples/m3-resolution-sample.json`) |

Exit codes: **0** every mint resolved with complete history, **3** partial (a mint failed, or its
pool list hit the page cap so the count is a floor), **1** failed (no mint resolved, auth error or
configuration error).

### The canonical rule (Phase 1 §4.4)

```
pools(mint)       = tokens/{mint}/pools pages 1..N  ∪  every pool already stored for the mint
launch_pool(mint) = argmin created_ts
                    tie-break 1: highest volume_usd.h24
                    tie-break 2: lexicographically smallest pool address
launch_ts(mint)   = created_ts(launch_pool)
sibling           = created <= launch_ts + 24h      (same launch event)
expansion         = created > launch_ts + 24h
```

The union matters: a pool discovery found earlier can be the real launch pool even when the
endpoint does not return it, and that is exactly how the "earlier pool found after ingestion" case
is corrected. The first pool in a response is never trusted — the list is unordered as far as the
selection is concerned.

Per-mint outcomes, all explicit and counted: `resolved`, `resolved_incomplete` (page cap or a
rejected pool in the list), `no_pools`, `no_eligible_pools` (nothing orderable), `api_failure`,
`budget_exhausted`, `not_observed` (explicit mint absent from the database), `write_failed`
(transaction rolled back).

### Identity confidence (spec §4.2)

| Level | Condition |
|---|---|
| `HIGH` | complete pagination, no rejected pool |
| `MEDIUM` | the page cap was reached and the chosen pool was on page 1 |
| `LOW` | a rejected/unusable pool in the list, the chosen pool is past page 1 at the cap, or resolution did not succeed |

Confidence only ever rises: a transient API failure cannot undo a `HIGH` from an earlier run.

### Database reconciliation

* One transaction **per mint** covering pool rows, token fields and flags. A failure writes nothing
  for that mint, so `token.canonical_pool` never points at a half-resolved set.
* `pool.relation` becomes `canonical` / `sibling` / `expansion`; `relation_reason` records
  `earliest_created`, `delta<=24h`, `delta>24h`, or `earliest_created;volume_tie` when the winner
  shared its timestamp with another pool.
* Stored pools the endpoint does not return are still re-related, so no row is left at `unknown`
  (which is what the work list looks for).
* `token.launch_ts` only moves earlier (`MIN`), `launch_day` follows it, `state` goes
  `DISCOVERED -> RESOLVED` and never back, `identity_confidence` only improves.
* A pool discovery marked `excluded` is never a candidate and its relation is never rewritten; a
  pool already attached to another mint is left alone and reported as a conflict.
* `pool_list_truncated` is flagged when the page cap is hit, so a floor is visible in the data.
* A finished `ingest_run` id is never reused (a second run in the same 30-minute window gets
  `-2`, `-3`, ...); a crashed run (`outcome='running'`) is re-entered instead of double-counted.

### Live run (2026-12-08 14:00 UTC)

Run against the M2 live database (the 46 launch tokens from `samples/m2-discovery-sample.json`;
the 13 excluded anchors are skipped by design). Full report: `samples/m3-resolution-sample.json`.

| Metric | Value |
|---|---|
| Mints | 46 considered, **46 resolved**, 2 with incomplete history, 0 failed |
| Pools fetched | 273 (226 new, 47 updated), 0 rejected |
| Relations | 46 `canonical`, 216 `sibling`, 11 `expansion` |
| `launch_ts` corrected | 4 tokens where discovery's earliest pool was not the real launch pool (8.7%) |
| Confidence | 44 `HIGH`, 2 `MEDIUM`, 0 `LOW` |
| Canonical coverage | **46/46** resolved tokens have a canonical pool; 0 dangling or non-canonical pointers |
| API calls | 54 on the first run (5 discovery + 49 expansion pages); a repeat run made **0 calls** (54 cache hits) and changed nothing |
| Incomplete history | 2 mints stopped at 4 pages = 80 pools (the observed Phase 1 floor); they stay `MEDIUM` and are flagged `pool_list_truncated` |

The 4 corrected launch timestamps are the point of the milestone: discovery alone understated the
launch age for 4 of 46 tokens, and the expansion call fixed them (Phase 1 measured 3/12).

### M3 limitations (deliberate)

* **The volume tie-break is applied but not stored.** `pool` has no volume column, so a timestamp
  tie is decided from the fetched payload at resolution time and only recorded as
  `relation_reason='earliest_created;volume_tie'`. Re-deriving it later would need the feed again.
* **I4 is looser than data-model §6.** The invariant now proves "canonical is one of the earliest
  pools" instead of requiring the smallest address among a timestamp tie, because the verified rule
  breaks that tie by volume first and volume is not in the schema. This is a documented,
  non-blocking gap between the two Phase 2 documents, not a schema change.
* **The 80-pool floor is a floor.** A token with more than 80 pools is not fully enumerated; the
  count is recorded and the confidence capped rather than pretending the list is complete.
* **`launch_ts` is the exact `pool_created_at`, not hour-floored.** The data-model §4.2 column
  comment says `hour_floor(...)` while spec §4.1 and Phase 1 use the exact timestamp; the exact
  value is stored and M5 floors to the bucket when it computes a candle index, so no metric value
  depends on the difference.
* **A pool may exist that neither discovery nor the first four pages returned.** Nothing can be
  done about that beyond the truncation flag; the next run re-checks the mint because the work list
  is "pools still at `relation='unknown'`".

## Observation job (M5)

`backend/jobs/observe.py` acquires three candle series per token through the verified client and
`backend/engine/metrics.py` turns them into the §7 metric contracts. The engine is pure — candles
and an instant in, a status and a value out — so every rule is tested without a database or a
network.

```bash
set -a; . ./.env; set +a                              # COINGECKO_API_KEY
./.venv/Scripts/python -m backend.jobs.observe        # every due eligible token
./.venv/Scripts/python -m backend.jobs.observe --mint <MINT> --mint <MINT>
./.venv/Scripts/python -m backend.jobs.observe --limit 5 --dry-run --report var/m5.json
```

| Flag | Default | Meaning |
|---|---|---|
| `--db` | `DB_PATH` or `var/rigzy.db` | target database (migrated on start) |
| `--mint` | all | observe only this mint (repeatable); bypasses the refresh throttle |
| `--limit` | `0` (no bound) | observe at most N tokens |
| `--max-age-days` | `8` | oldest launch that is observed automatically |
| `--refresh-seconds` | `3300` | skip a token seen more recently than this |
| `--dry-run` | off | fetch and compute without writing candles, metrics or flags |
| `--report` | none | write the sanitized JSON run report (`samples/m5-observation-sample.json`) |

Exit codes: **0** every token observed and every series fetched, **3** partial (a token or a
series failed, the budget stopped the run, or a named mint is not in the database), **1** failed
(nothing observed, auth error or configuration error).

### What a run does

| Series | Scope | Feeds |
|---|---|---|
| `token_ohlcv` `hour` | token | price change 1h / 6h / 24h / 7d (§7.2) |
| `pool_ohlcv` `hour` | canonical pool | inactivity (§7.4), token-vs-pool agreement (§7.6) |
| `pool_ohlcv` `day` | canonical pool | volume decay (§7.3) |

* **Bounded, never future-dated.** Every window is `min(launch + window, now)`; the hourly window
  is 8 days, the daily window 9. A future `before_timestamp` makes the source return a
  recency-biased slice.
* **Closed buckets are immutable.** A candle whose bucket has ended is written once and never
  rewritten; only the open bucket is refreshed. A rerun therefore changes no history.
* **Time is never merged.** `candle.bucket_ts` is the source clock, `retrieved_at` is when that
  body was fetched (a cache hit keeps the original time), `computed_at` is when the metric was
  calculated.
* **One transaction per mint.** Candles, metric rows, components, flags and the token counters
  either all land or none does.
* **Canonical pool only.** Pool series come from `token.canonical_pool`, never from an aggregate,
  and `pool.reserve_usd_current` is never read.

### The metric contracts

**Price change (1h, 6h, 24h, 7d).** Entry is the open of the first hourly candle at or after the
launch-hour bucket; the target is the close of the candle covering `launch_ts + horizon`. A
horizon is `NOT_YET_ELAPSED` until its bucket has closed (`now < launch + horizon + 1h`), so no 7d
value can exist early. An entry at or below `1e-8` is `UNDEFINED_BASIS`.

**Volume decay.** `day+7 / day+1` from daily pool volume, with the partial day 0 recorded as the
`v0_partial` component and kept out of the ratio. Needs `now >= launch + 8d`; a missing day+1 or
day+7 bucket is `GAP`; a measured day+1 volume of zero is `NOT_COMPUTABLE_NO_DAY1_VOLUME`.

**Observed inactivity.** Zero-volume share of the pool hourly buckets in
`[hour_floor(launch), min(launch + 24h, now))` — the divisor is the bucket count in the window,
as §7.4 defines it. Fewer than 12 expected buckets is `INSUFFICIENT_WINDOW`; under 90% coverage
is `GAP`.

**Series agreement.** Token and pool hourly closes are compared over overlapping closed buckets.
Above 1% the price metrics switch to the pool series, the `series_mismatch` flag is set and
identity confidence drops one level.

Statuses are exactly the seven of §7: `COMPUTED`, `NOT_YET_ELAPSED`, `INSUFFICIENT_WINDOW`,
`GAP`, `UNAVAILABLE`, `UNDEFINED_BASIS`, `NOT_COMPUTABLE_NO_DAY1_VOLUME`. A failed request is
`UNAVAILABLE`, an absent candle is `GAP`, and a genuine zero-volume candle is data. A `COMPUTED`
row is never replaced by `UNAVAILABLE`.

### Live run (2026-12-09 19:30 UTC)

Bounded run against the M3 live database, three explicit mints (Blip, QBTC, LAURA). Full report:
`samples/m5-observation-sample.json`.

| Metric | Value |
|---|---|
| Tokens | 3 considered, **3 observed**, 0 partial, 0 failed |
| Series | 9 requested, **9 ok**, 0 failed |
| Candles | 296 new, 0 updated, 0 already closed |
| Metric rows | 18 written, **5 `COMPUTED`**, 13 explicit statuses |
| Price 1h / 6h / 24h | `COMPUTED` 2 / 1 / 1; the rest `GAP` (the source has no bucket for the target hour) |
| Price 7d, volume decay | `NOT_YET_ELAPSED` 3 and 3 — every token is younger than 8 days |
| Inactivity | `COMPUTED` 1, `GAP` 2 (under 90% bucket coverage) |
| Series agreement | 2 tokens above 1%: price metrics use pool prices, confidence `HIGH -> MEDIUM`, flagged |
| API calls | 9 (0 cache hits, 0 retries), budget `ok` |

The gaps are the point: a missing bucket is reported as `GAP`, never as a zero price or zero
volume. An earlier two-token run on the 31-hour-old launches produced the same shape (45 candles,
2 `COMPUTED` of 12 rows).

### Test coverage

* `backend/tests/test_metrics.py` — 39 engine tests plus the Phase 1 replay: 60 recorded rows
  re-derived through the engine (19/19/17/3 price statuses and values, 3 decay values, 19
  inactivity values), asserted status by status and value within `1e-4` of the recorded percent.
* `backend/tests/test_observe.py` — 25 job tests: happy path, idempotent rerun, cache reuse,
  closed-bucket immutability, failed/empty/malformed series, budget exhaustion, dry run, series
  mismatch and the confidence drop, partial entry bucket, eligibility, bounds, the three clocks,
  the 7d gate and the AC14 check that `reserve_usd_current` is never read.

### M5 limitations (deliberate)

* **The 7d metric cannot exist before day 8.** This is a clock rule, not a defect; `NOT_YET_ELAPSED`
  is the honest answer.
* **A GAP stays a GAP.** The job writes the status and moves on. A later run only fills the bucket if
  the source starts returning it; nothing is back-filled from a neighbouring candle.
* **Two tokens switched to pool prices in the live run.** That is §7.6 working, but it also means
  their price rows are pool-scoped and their confidence is one level lower.
* **Hourly history is fetched in one request** (`limit=1000`), which covers the 8-day window with
  room to spare; a token with more than 1000 hourly buckets inside its window is out of scope.

## Cohort engine (M6)

`backend/engine/cohorts.py` turns one metric value into a rank against comparable launches, and
`backend/jobs/cohort_snapshot.py` stores the result. The engine is pure — observations in, a
status and a percentile out — so every matching and tie rule is tested without a database.

```bash
./.venv/Scripts/python -m backend.jobs.cohort_snapshot                 # every eligible token
./.venv/Scripts/python -m backend.jobs.cohort_snapshot --mint <MINT>   # one mint (repeatable)
./.venv/Scripts/python -m backend.jobs.cohort_snapshot --limit 20 --dry-run
./.venv/Scripts/python -m backend.jobs.cohort_snapshot --as-of 2026-12-10T11:00:00Z --report var/m6.json
```

| Flag | Default | Meaning |
|---|---|---|
| `--db` | `DB_PATH` or `var/rigzy.db` | target database (migrated on start) |
| `--mint` | all | snapshot only this mint (repeatable) |
| `--limit` | `0` (no bound) | snapshot at most N eligible tokens |
| `--as-of` | now | the generation's clock; the snapshot hour is floored from it |
| `--horizon` | all four | restrict to `1h`, `6h`, `24h`, `7d` (repeatable) |
| `--dry-run` | off | evaluate and report without writing cells or snapshots |
| `--report` | none | write the sanitized JSON run report (`samples/m6-cohort-sample.json`) |

Exit codes: **0** every considered token snapshotted, **3** partial (a write failed, or a named
mint is not eligible), **1** failed (nothing snapshotted, or a database error).

### What a snapshot is

A subject is a token with a canonical pool, `identity_confidence` of `HIGH` or `MEDIUM`, a state
other than `EXCLUDED`, and at least one `COMPUTED` price metric. For each horizon the job walks
the §6.2 ladder — **EXACT** (same launch day, DEX, quote class) → **DROP_DEX** → **DROP_QUOTE** →
**WEEK** → **MONTH** — and stops at the first rung with at least 20 COMPUTED peers. If none
reaches 20, the widest rung is published with its count and `INSUFFICIENT_SAMPLE`.

* **Initial liquidity is not a key.** No historical reserve series exists, so a current reserve
  would be an invented comparison (§6.1). It is not read.
* **Symbols are not identity.** Membership is by mint and canonical pool only.
* **The subject is never its own peer.** `cohort_cell` counts every member; the subject's
  percentile is computed over the members minus itself.
* **`LOW` confidence is not scored**, and neither are tokens without a canonical pool.
* **Incomplete history is not verified history.** A peer whose metric is `GAP`, `UNAVAILABLE` or
  `NOT_YET_ELAPSED` stays out of the distribution and is counted in `excluded_by_status`.

### The numbers

`percentile = (less + 0.5 × equal) / n` over the COMPUTED peer values (§7.5); ties count one half,
so the result does not depend on peer order. Quartiles use linear interpolation between order
statistics (Hyndman–Fan type 7), so `p50` of an even sample is the mean of the two middle values.
Stored percentiles are ratios (0..1), like every other metric here; the API will show 0..100.

| Constant | Value | Effect below it |
|---|---|---|
| `MIN_PERCENTILE_PEERS` | 20 | `INSUFFICIENT_SAMPLE`, no percentile, no quartiles |
| `MIN_7D_PEERS` | 20 | 7d is `ACCUMULATING` with `n`, never a placeholder |
| `MIN_MEDIAN_PEERS` | 10 | a peer median exists but is not persisted (see limitations) |

### Schema note (migration 0002)

The approved `cohort_cell` (§4.8) is one row per cell: it has no subject column and no percentile
column, so it cannot represent *"this token ranked at 0.83 in this cell at 11:00"* — the result
M6 has to persist. Migration 0002 therefore adds `cohort_snapshot`, documented in
`research/PHASE_2_DATA_MODEL.md` §4.8b; `cohort_cell` is unchanged and still caches each
distribution.

Each snapshot **freezes** the benchmark it was ranked against (level, window, peer counts,
quartiles). `cohort_cell` is upserted in place, so a snapshot that only pointed at a cell would
change meaning when new peers arrived; this one stays readable. `snapshot_at` is the UTC hour,
so re-running the same clock rewrites the same rows (`PRIMARY KEY (mint, horizon, snapshot_at)`)
instead of appending duplicates.

### Live run (2026-12-10 11:00 UTC)

First `observe` was run on the M3 database to give the cohort job real inputs: 45 tokens, 135
series, 0 failures. Then the cohort job. Full report: `samples/m6-cohort-sample.json`.

| Metric | Value |
|---|---|
| Tokens | 33 considered, **33 processed**, 0 skipped, 0 failed |
| Snapshots | **55 written** — 33 `COMPUTED`, 22 `INSUFFICIENT_SAMPLE`, 0 `ACCUMULATING` |
| Cells | 6 written, 4 `COMPUTED` |
| Cohort sizes | n=32: 4 · n=28: 1 · n=27: 3 · n=24: 25 · n=10: 22 |
| Levels | EXACT 25 · DROP_DEX 3 · DROP_QUOTE 1 · WEEK 4 · MONTH 22 |
| Percentiles | 0.00 to 1.00, mean 0.56 |
| 7d | no snapshots: all 45 tokens are younger than 8 days (`NOT_YET_ELAPSED`) |
| Excluded peers | `GAP` only — 7, 9, 10 and 32 peers per cell |

Computed cells (ratios):

| Cell | Level | n peers / computed | p25 | p50 | p75 |
|---|---|---|---|---|---|
| `1h\|2026-12-08\|pump-fun\|SOL` | EXACT | 32 / 25 | -0.567 | -0.190 | -0.0004 |
| `1h\|2026-12-08\|*\|SOL` | DROP_DEX | 37 / 28 | -0.611 | -0.151 | 0.0098 |
| `1h\|2026-12-08\|*\|*` | DROP_QUOTE | 38 / 29 | -0.567 | -0.112 | 0.0013 |
| `1h\|2026-12-07\|*\|*` | WEEK | 43 / 33 | -0.322 | -0.047 | 0.154 |

The 6h and 24h snapshots widened all the way to `MONTH` and still found 10 computed peers, so
they are `INSUFFICIENT_SAMPLE` by design rather than published on a thin sample. Rerunning the
job in the same hour left 55 rows, not 110.

Hand check against the database: for the top-ranked 1h subject in
`1h|2026-12-08|pump-fun|SOL`, 24 computed peers, 24 below it, none equal → `(24 + 0)/24 = 1.00`,
which is the stored percentile; the stored `p25/p50/p75` reproduce exactly.

### Test coverage

* `backend/tests/test_cohorts.py` — 21 engine tests: age-bucket edges, ladder order and anchors,
  DEX and quote separation, launch-period windows, self-exclusion, hand-computed percentiles and
  ties, order independence, quantiles, the 20-peer and 7d gates, `excluded_by_status`, and rung
  selection.
* `backend/tests/test_cohort_snapshot.py` — 23 job tests: exact cell membership, self-exclusion,
  the widening ladder, availability and confidence filtering, tokens without a canonical pool,
  insufficient samples and I8, 7d accumulating, missing metric rows, idempotent reruns,
  cross-database reproducibility, dry run, transaction rollback, invariants after a full run,
  CLI exit codes and the AC14 static check.

### M6 limitations (deliberate)

* **7d is empty until the cohort is old enough.** Every token in the live database is younger
  than 8 days, so there is no 7d benchmark yet. That is the clock, not a defect.
* **The 10–19 peer median is not persisted.** I8 forbids quartiles on a non-`COMPUTED` cell and
  a cell is only `COMPUTED` at 20 peers, so `cohort_cell` stores `p50` only from 20 peers up.
  The engine reports `median_available` so a later read layer can honour the 10-peer rule.
* **Widened cells mix launch days.** At `WEEK` and `MONTH` the comparison includes other days'
  launches. The level and window are stored with every snapshot so this is never mistaken for an
  exact-day comparison.
* **`age_bucket` is recorded, not matched.** Matching uses the shared `launch_day` plus a metric
  measured at exactly `t0 + h`; an exact age-bucket filter would split a valid single-day cohort
  across bucket edges.
* **Old generations accumulate.** Snapshots are kept per hour on purpose; pruning them belongs to
  the `cleanup` job (§5.2), which is not part of M6.
* **Only price change has cells.** Volume decay and inactivity have no cohort vocabulary in §6.1.

## Read API (M7)

`backend/app.py` serves a read-only FastAPI application over the same SQLite file the jobs write.
It owns no metric logic: every number is the row M5 or M6 persisted. All SQL lives in
`backend/db/repo.py`, every connection is opened with `PRAGMA query_only = ON`, and there is no
write route.

```bash
./.venv/Scripts/python -m backend.app --db var/m2_discovery.db --port 8000
# interactive schema: http://127.0.0.1:8000/docs
```

| Route | Returns |
|---|---|
| `GET /health` | **liveness only**: database readable, row counts, size (503 when unreadable) |
| `GET /health/ingestion` | **freshness**: per-stage status and last success, explicit stale reasons, failed/partial run counts (503 when not healthy) |
| `GET /api/tokens/{mint}` | identity, launch time and age, canonical pool, pools, history completeness, freshness |
| `GET /api/tokens/{mint}/metrics` | price change 1h/6h/24h/7d, volume decay with components, inactivity, entry price |
| `GET /api/tokens/{mint}/benchmarks` | per horizon: cohort level, peers, percentile and quartiles, or the reason there is none |

Rules the API keeps:

* **A mint is the only identity.** The path parameter is validated as base58 (32–44 characters);
  anything else is `422` with `INVALID_MINT` before a query runs.
* **Unknown mint is a real answer.** `404` with `TOKEN_NOT_OBSERVED` and an explanation, never an
  empty page and never a fabricated token.
* **Statuses stay distinct.** `value` and `display` are `null` unless the status is `COMPUTED`, so
  `GAP`, `NOT_YET_ELAPSED`, `INSUFFICIENT_WINDOW`, `UNAVAILABLE`, `UNDEFINED_BASIS` and
  `NOT_COMPUTABLE_NO_DAY1_VOLUME` cannot be read as zero. Each carries a `status_text`.
* **One error body.** Every failure is `{"error": {"code", "message"}}` with the matching status.
* **No leakage.** No key, no database path and no request-ledger total appears in a response.
* **CORS.** `CORS_ALLOW_ORIGINS` (comma separated) defaults to `http://localhost:3000` and
  `http://127.0.0.1:3000`.
* **Caching.** API reads send `Cache-Control: public, s-maxage=60, stale-while-revalidate=300`, which
  matches the frontend's `revalidate = 60`.

## Frontend (M7)

Next.js App Router, TypeScript in strict mode, CSS modules, no UI library and no Tailwind.
Server Components do the fetching, so the browser never holds an API URL with more than public
read access.

```bash
cd frontend
npm install
cp .env.example .env.local        # API_BASE_URL=http://127.0.0.1:8000
npm run dev                       # http://127.0.0.1:3000
npm run typecheck                 # tsc --noEmit
npm run build                     # production build
```

| Screen | Route | Content |
|---|---|---|
| Landing and search | `/` | identity, tagline, one mint input with validation, method, scope |
| Analysis | `/token/[mint]` | identity, qualification banner, four price tiles, volume and inactivity, cohort panel, coverage table, canonical pool, freshness |

* **Every tile renders the backend status.** A computed value shows its `display`; anything else
  shows the status text (`not yet available`, `data gap`, `API coverage missing`, …) and no number.
* **The cohort panel states its level.** Percentile, peer counts, quartiles and the level actually
  used (`EXACT`, `DROP_DEX`, `DROP_QUOTE`, `WEEK`, `MONTH`), plus a restrained range chart: the band
  is p25–p75, the line is the median, the marker is this launch.
* **One chart, no decoration.** No liquidity chart, because no reserve history is collected.
* **States.** Loading skeleton, `error.tsx` with a retry button for API failures, and a distinct
  "not observed" page for `404` that never falls back to sample data.
* **Responsive.** Tiles go from four columns to two to one; the coverage table scrolls horizontally
  on narrow screens.

Design tokens live in `frontend/app/globals.css`: background `#121212`, surfaces `#1E1E1E`, one
line colour, white text, and green/red only for a signed price move.

### M7 verification

* `backend/tests/test_api.py` — 17 tests: valid token, invalid mint (422), unknown mint (404),
  partially populated token, truncated pool list, distinct metric statuses, missing horizon,
  volume and inactivity components, computed and insufficient benchmarks, a horizon without a
  value, health 200 and 503, CORS, no path or secret leakage, and the query-only connection.
* Full suite: **358 passed**.
* `npm run typecheck` and `npm run build` both exit 0.
* Live check on `var/m2_discovery.db`: the token page renders measured values, `not yet available`
  for 7d and an `INSUFFICIENT_SAMPLE` message for 6h instead of any number.
* `samples/m7-implementation-report.md` holds the evidence and the list of what was not visually
  reviewed.

## Ingestion scheduler (M8)

`backend/jobs/schedule.py` runs the four existing jobs in dependency order. It adds no business
logic: each stage calls the same `run_discovery` / `run_resolution` / `run_observation` /
`run_cohorts` function the CLI calls.

```bash
set -a; . ./.env; set +a
./.venv/Scripts/python -m backend.jobs.schedule --db var/m2_discovery.db --once
./.venv/Scripts/python -m backend.jobs.schedule --db var/m2_discovery.db --dry-run
./.venv/Scripts/python -m backend.jobs.schedule --db var/m2_discovery.db --backup-dir var/backups
```

| Stage | Interval | Depends on | API calls |
|---|---|---|---|
| `discover` | 30 min | — | list feeds, paginated |
| `resolve` | 30 min | `discover` | `tokens/{mint}/pools`, cached |
| `observe` | 60 min | `resolve` | OHLCV per window, 55 min per-token throttle |
| `cohort_snapshot` | 60 min | `observe` | none (derived from stored metrics) |

The loop (one cycle per minute) keeps four rules:

* **No overlap.** A stage does not start while an earlier run of it is still `running`. A run that
  is older than two hours is closed as `failed` with an `abandoned` error, then the stage may run.
  A crash never becomes a success and never blocks the pipeline for good.
* **Order.** A cycle stops the chain when a stage fails: the later stages are recorded as `blocked`,
  not `ok`.
* **Freshness.** A stage whose last `ok` run is younger than its interval is skipped, so a restart
  does not repeat API work. `partial` does not count as fresh.
* **Honest outcomes.** The scheduler copies each job's own `ok`/`partial`/`failed` and stops the
  cycle if the client reports budget exhaustion. Exit code 0 means every executed stage was `ok`,
  3 means partial or blocked, 1 means failed.

Run one scheduler process. SQLite is a file, so two schedulers would only race each other.

## Deployment (M8)

One Fly.io machine with one volume, plus the frontend on Vercel. That is the Phase 2 plan
(architecture §8): no managed database, no queue, no extra service.

```bash
fly launch --no-deploy --name rigzy-api --region iad   # once, if the app does not exist
fly volumes create rigzy_data --size 1 --region iad    # the persistent database
fly secrets set COINGECKO_API_KEY=... CORS_ALLOW_ORIGINS=https://<frontend-domain>
fly deploy --ha=false
fly scale count api=1 scheduler=1
```

| Item | Value |
|---|---|
| Database | `/data/rigzy.db` on the `rigzy_data` volume — **never** the container filesystem |
| API process | `python -m backend.app --db /data/rigzy.db --host 0.0.0.0 --port 8000` |
| Scheduler process | `python -m backend.jobs.schedule --db /data/rigzy.db --backup-dir /data/backups` |
| Health check | `GET /healthz`, every 30 s — liveness only, so a late job never restarts the API |
| Secrets | `COINGECKO_API_KEY`, `CORS_ALLOW_ORIGINS` via `fly secrets`; never in `fly.toml` |
| Frontend env | `API_BASE_URL=https://rigzy-api.fly.dev` (server-side only, set in Vercel) |
| Migrations | applied by the API at start and by the scheduler on every cycle (`init_db`) |

`fly.toml`, `backend/Dockerfile` and `.dockerignore` hold this configuration. The image runs as a
non-root user (uid 10001) that owns `/data`; SQLite needs write access to the volume for WAL files.

### Backup and restore

```bash
# backup: consistent copy while jobs write, integrity-checked, keeps 7 daily files
fly ssh console -a rigzy-api -C "python scripts/backup_db.py --db /data/rigzy.db --out /data/backups --keep 7"
fly sftp get /data/backups/rigzy-YYYYMMDD.db ./rigzy-backup.db

# restore (stops nothing, but do it with the scheduler stopped)
fly ssh console -a rigzy-api -C "python scripts/restore_db.py --from /data/backups/rigzy-YYYYMMDD.db --db /data/rigzy.db --force"
fly ssh console -a rigzy-api -C "python -m backend.db.migrate --check --db /data/rigzy.db"
```

The scheduler writes one verified backup per UTC day at 03:xx to `/data/backups` and prunes older
files, so a redeploy, a crash or a bad write is recoverable without a second service. `cp` of a live
WAL database is not a backup; `scripts/backup_db.py` uses the SQLite online backup API and fails if
the copy does not pass `PRAGMA integrity_check`.

### M8 verification

* `backend/tests/test_schedule.py` — 16 tests: order, freshness, overlap, abandoned-run takeover, dependency blocking, crash isolation, partial reporting, dry run, skip, force, backup.
* `backend/tests/test_backup.py` — 6 tests: consistent copy, integrity failure, restore refusal, side-file removal, pruning.
* `backend/tests/test_api.py` — liveness vs freshness, stale reason, missing stage, partial stage, per-day failure counts, interval parity with the scheduler.
* `scripts/verify_frontend.py` compares the rendered pages against API payloads.
* `samples/m8-production-report.md` — deployment status, pipeline evidence, soak figures and the list of what is still unverified.

## Invariants

CHECK, PRIMARY KEY and FOREIGN KEY enforce what SQL can express. `backend/db/invariants.py`
covers the rest of data-model §6, with one definition shared by the CLI and the tests:
I1 (no score on an excluded token), I2 (value only when computed), I4 (one canonical pool,
the earliest by `created_ts`, ties by address), I5 (canonical pool exists, belongs to the
token, is marked canonical, and is referenced), I7 (candle subject matches its scope), I8
(quartiles only when computed), I9 (computed inactivity keeps observed/expected counts).

I3 (closed buckets are immutable) is enforced by the M5 writer, which never rewrites a closed
row, and asserted by `backend/tests/test_observe.py`. I6 (no code reads
`pool.reserve_usd_current` outside display) is checked there too, by parsing the observation
module's code rather than its prose, and again for the cohort modules.

I8 also guards `cohort_snapshot` structurally: CHECK constraints require a percentile and `p50`
if and only if the status is `COMPUTED`, and forbid every quartile otherwise.

## Notes on the model

* `token.canonical_pool` is intentionally **not** a foreign key: the `token ↔ pool` pair is
  circular and SQLite cannot express it. Invariant I5 is the substitute and is tested.
* `candle.subject` is polymorphic (mint or pool address) and therefore also not a foreign
  key. Deleting a token leaves its candles behind; removing them is explicit, and I7 reports
  the orphan rows.
* `pool.reserve_usd_current` is a snapshot for display and is never read as history.

## Known limitations (M1)

* Credit accounting is an assumption: 1 credit per request, capped by call count. There is no
  usage header to read (spec §11.2), so the caps are reconciled weekly by hand.
* Only the two verified OHLCV granularities exist; minute/second data stays out of scope.
* `pool_detail` is uncached because the architecture defines no TTL for it.
* `pool_detail` returns attributes only; the side-loaded `included` tokens (base/quote mint)
  are not surfaced by the wrapper. Base/quote mints must come from a list feed for M2.
* The sandbox itself has no scheduler or job runner yet — the client is a library, and the
  jobs that use it arrive in M2/M3/M5.

## Not in this milestone

Wallets, trading, generated predictions, alerting, and the `freeze_mature` and `cleanup` jobs of
spec §5.2 (the daily backup replaces nothing in M8; those two jobs remain unimplemented).
