# Rigzy

Solana token-launch intelligence. This repository contains the Phase 0/1/2 research
deliverables, the **M0 database foundation**, the **M1 CoinGecko client** and the **M2 discovery
job**. Token resolution, metrics, the read API and the UI are not implemented yet.

## Status

| Milestone | Scope | State |
|---|---|---|
| Phase 0 | Data feasibility | complete (`research/PHASE_0_DATA_FEASIBILITY.md`) |
| Phase 1 | Cohort validation | complete (`research/PHASE_1_COHORT_VALIDATION.md`) |
| Phase 2 | MVP spec, data model, architecture | complete (`research/PHASE_2_*.md`) |
| M0 | SQLite schema + migration foundation | complete |
| M1 | CoinGecko client: throttle, retries, ledger, cache | complete |
| **M2** | **`discover` job: new_pools/megafilter/trending, pool upsert, age + major-pair classification** | **complete** |
| M3–M8 | resolution, metrics, cohorts, API, UI, deploy | not started |

M2 stores raw pool records and the launched mint's first-seen creation time; it does not decide
the canonical pool (`relation` stays `unknown` until M3), fetch candles or expose a route.

## Layout

```
backend/
  config.py              DB path, pragmas, client defaults
  db/
    schema.sql           migration 0001: 11 tables, 11 indexes, 3 views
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
  tests/                 pytest suite (schema, migrations, client, cache, budget, discovery)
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

## Invariants

CHECK, PRIMARY KEY and FOREIGN KEY enforce what SQL can express. `backend/db/invariants.py`
covers the rest of data-model §6, with one definition shared by the CLI and the tests:
I1 (no score on an excluded token), I2 (value only when computed), I4 (one canonical pool,
the earliest by `created_ts`, ties by address), I5 (canonical pool exists, belongs to the
token, is marked canonical, and is referenced), I7 (candle subject matches its scope), I8
(quartiles only when computed), I9 (computed inactivity keeps observed/expected counts).

I3 (closed buckets are immutable) and I6 (no code reads `pool.reserve_usd_current` outside
display) belong to the writer and the serializer, so they land with M5/M7 as the data model
states.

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

Token resolution and canonical-pool selection (M3), metric computation (M5), cohort snapshots
(M6), API routes (M4/M7), frontend (M7), deployment and soak (M8).
