# Phase 2 — Rigzy Data Model (MVP)

**Status:** authoritative for milestone M0. Companion to `PHASE_2_MVP_SPEC.md` (§4 identity, §5 acquisition,
§6 cohorts, §7 metric contracts) and `PHASE_2_ARCHITECTURE.md`.
**Engine:** SQLite 3.40+ (WAL), single writer, epoch-second integers, no ORM.
**Scope:** the tables, keys and invariants needed by AC1–AC18 and nothing else. No accounts, no wallets,
no orders, no liquidity history.

---

## 1. Principles

1. **Mint is the identity.** `token.mint` is the primary key. No table is keyed by symbol, name, or pool
   address alone. Two mints sharing a symbol are two rows (Phase 1 observed 12 `POPPY` mints in one snapshot).
2. **One row per fact, natural key defined.** Every table has a documented natural key; every ingest is an
   upsert on that key, so re-running a job cannot duplicate a fact (AC12).
3. **Source time and retrieval time are different columns.** `bucket_ts` / `created_ts` / `launch_ts` are the
   source clock. `retrieved_at` / `computed_at` / `first_seen_at` are our clock. They are never merged (AC13).
4. **No value where there is no measurement.** `metric.value` is `NULL` unless `status = 'COMPUTED'`, enforced
   by a `CHECK`. "Unavailable" is a status, never `0` (AC5, AC6, AC8).
5. **Immutability of closed buckets.** A candle whose bucket has closed is never rewritten; the cache and the
   candle table both enforce it, which is what makes a repeat run free (AC16).
6. **Derived data is recomputable.** Every row in `metric`, `metric_component` and `cohort_cell` can be
   dropped and rebuilt from `candle` with the same code. They are a cache with provenance, not a second truth.
7. **Snapshot columns are labelled.** `pool.reserve_usd_current` exists for display and is named so that no
   reviewer can mistake it for a historical reserve series (AC14).

---

## 2. Entity overview

```
                          ┌───────────────┐
                          │ ingest_run    │  one row per job execution
                          └──────┬────────┘
              ┌──────────────────┼───────────────────┬──────────────┐
              │                  │                   │              │
     ┌────────▼──────┐   ┌───────▼───────┐   ┌───────▼──────┐  ┌────▼───────┐
     │ api_request   │   │ candle        │   │ metric       │  │ http_cache │
     │ (ledger)      │   │ (source data) │   │ (+component) │  │ (responses)│
     └───────────────┘   └───────▲───────┘   └───────▲──────┘  └────────────┘
                                 │                   │
                          ┌──────┴───────┐    ┌──────┴───────┐
                          │ pool         │    │ token        │
                          │ (market rec) │◄───┤ (identity)   │◄── token_flag
                          └──────┬───────┘    └──────┬───────┘
                                 │                   │
                                 └──────►  cohort_cell (per horizon × launch_day × dex × quote_class)
```

* `token` 1—N `pool`: the pool that launched the token is `relation='canonical'`; pools created ≤24h later are
  `sibling`; later ones are `expansion` (spec §4.1). Siblings and expansions are market records **and are never
  counted as launches** (AC3).
* `candle` is one table for two series scopes: `series_scope='token'` (subject = mint, the primary price
  series) and `series_scope='pool'` (subject = pool address, used for pool-scoped volume and inactivity).
  They are kept side by side rather than in two tables because every read path already carries a scope
  discriminator and the equivalence gate (§7.6) has to compare them.
* `metric` is the read model the API serves. `metric_component` holds the named intermediates the contract
  requires (`entry`, `target`, `v0_partial`, `v1`, `v7`, `v30`, `zero_buckets`, `observed_buckets`,
  `expected_buckets`) so a displayed number is auditable without re-querying candles. The earlier draft had
  separate `volume_summary` and `inactivity` tables; they are collapsed here into `metric` +
  `metric_component` because a duplicated verdict is a synchronization bug waiting to happen. `volume_summary`
  becomes a **view** (§4.10).

---

## 3. Conventions

| Convention | Rule |
|---|---|
| Timestamps | `INTEGER` epoch seconds, UTC. Names ending `_ts` are source clock; `*_at` are our clock. |
| Date strings | `TEXT` `'YYYY-MM-DD'` in UTC, only where a calendar day is the key (`launch_day`, cohort windows). |
| Money/price | `REAL`. Values are USD; prices are USD per whole token. No integer scaling in the MVP. |
| Ratios | `REAL`, stored as a ratio (`0.0714`), not a percent. Percent is a presentation concern. |
| Enumerations | `TEXT` with a `CHECK IN (...)`, never an integer code. |
| Booleans | `INTEGER` `0/1` with a `CHECK`. |
| JSON | `TEXT` containing valid JSON, used only for non-queryable blobs (`ingest_run.counters`, `cohort_cell.excluded_by_status`). |
| Deletes | Cascades from `token`. Nothing else is deleted except pruned cache and observations of excluded pools (§9). |

---

## 4. DDL

Executed in this order by the M0 migration runner. Fence blocks are executed verbatim.

### 4.1 Pragma, migration ledger, run ledger

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE schema_migration (
  version    INTEGER PRIMARY KEY,
  name       TEXT NOT NULL,
  applied_at INTEGER NOT NULL
);

CREATE TABLE ingest_run (
  run_id      TEXT PRIMARY KEY,                 -- 'observe-20261207T1600Z-7f3a'
  job         TEXT NOT NULL CHECK (job IN
                ('discover','resolve','observe','freeze_mature','cohort_snapshot','cleanup')),
  started_at  INTEGER NOT NULL,
  finished_at INTEGER,
  outcome     TEXT NOT NULL DEFAULT 'running'
                CHECK (outcome IN ('running','ok','partial','failed')),
  counters    TEXT NOT NULL DEFAULT '{}'        -- JSON: {"calls":412,"tokens":180,"errors":2}
                CHECK (json_valid(counters)),
  error       TEXT
);
```

`outcome='partial'` means some work items failed but the run completed. It exists so that "the job ran" and
"the data is complete" never get conflated.

### 4.2 Token identity

```sql
CREATE TABLE token (
  mint                TEXT PRIMARY KEY,          -- base58, 32-44 chars, validated in code
  symbol              TEXT,                      -- display only, never an identity
  name                TEXT,
  launch_ts           INTEGER NOT NULL,          -- hour_floor(earliest pool created_ts), source clock
  launch_day          TEXT NOT NULL,             -- UTC 'YYYY-MM-DD' derived from launch_ts
  canonical_pool      TEXT,                      -- pool.address; intentionally not an FK (see note)
  canonical_source    TEXT NOT NULL DEFAULT 'earliest_created'
                        CHECK (canonical_source IN ('earliest_created')),
  identity_confidence TEXT CHECK (identity_confidence IN ('HIGH','MEDIUM','LOW')),
  state               TEXT NOT NULL DEFAULT 'DISCOVERED'
                        CHECK (state IN ('DISCOVERED','RESOLVED','OBSERVING','FROZEN','EXCLUDED')),
  observation_count   INTEGER NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
  first_observed_at   INTEGER,
  last_observed_at    INTEGER,
  frozen_at           INTEGER,
  created_at          INTEGER NOT NULL,
  updated_at          INTEGER NOT NULL,
  CHECK (launch_day = strftime('%Y-%m-%d', launch_ts, 'unixepoch'))
);

CREATE INDEX idx_token_launch_day ON token(launch_day);
CREATE INDEX idx_token_observe    ON token(state, launch_ts);   -- drives the hourly work list
CREATE INDEX idx_token_latest     ON token(first_observed_at DESC);
```

**Note on `canonical_pool`:** it is not a foreign key because `pool` rows reference `token` and resolution
writes both inside one transaction with `PRAGMA foreign_keys=ON`; the integrity check is a trigger-free
assertion test in M0 (`canonical_pool` must exist and must have `relation='canonical'`). A `DEFERRABLE` FK is
not available in SQLite, and a nullable circular FK would let a dangling pointer through silently anyway.

### 4.3 Pools (market records)

```sql
CREATE TABLE pool (
  address             TEXT PRIMARY KEY,
  mint                TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  dex                 TEXT NOT NULL,             -- 'pumpswap', 'raydium', ...
  quote_mint          TEXT,
  quote_symbol        TEXT,
  quote_class         TEXT NOT NULL DEFAULT 'OTHER'
                        CHECK (quote_class IN ('SOL','STABLE','OTHER')),
  created_ts          INTEGER NOT NULL,          -- source clock, from the pool object
  relation            TEXT NOT NULL DEFAULT 'unknown'
                        CHECK (relation IN ('canonical','sibling','expansion','unknown','excluded')),
  relation_reason     TEXT,                      -- 'earliest_created' | 'delta<=24h' | 'delta>24h'
  category            TEXT
                        CHECK (category IN ('candidate','major_asset_pair','other_exclusion','duplicate_pool')),
  exclusion_reason    TEXT,
  reserve_usd_current REAL,                      -- CURRENT snapshot. Never a metric input (AC14).
  reserve_usd_at      INTEGER,                   -- when that snapshot was read
  page_index          INTEGER,                   -- which /pools page produced it (truncation audit)
  first_seen_at       INTEGER NOT NULL,
  updated_at          INTEGER NOT NULL
);

CREATE INDEX idx_pool_mint_created ON pool(mint, created_ts);
CREATE INDEX idx_pool_relation     ON pool(mint, relation);
```

`relation='unknown'` is the state between `discover` and `resolve`. It is a real state, not a null, because it
tells the resolver exactly what to do next after a crash.

### 4.4 Candles (the only source data table)

```sql
CREATE TABLE candle (
  series_scope TEXT NOT NULL CHECK (series_scope IN ('token','pool')),
  subject      TEXT NOT NULL,                    -- mint when scope=token, pool address when scope=pool
  timeframe    TEXT NOT NULL CHECK (timeframe IN ('hour','day')),
  bucket_ts    INTEGER NOT NULL,                 -- UTC floor of the candle, source clock
  open         REAL,
  high         REAL,
  low          REAL,
  close        REAL,
  volume_usd   REAL,
  is_closed    INTEGER NOT NULL DEFAULT 1 CHECK (is_closed IN (0,1)),
  retrieved_at INTEGER NOT NULL,
  run_id       TEXT NOT NULL REFERENCES ingest_run(run_id),
  PRIMARY KEY (series_scope, subject, timeframe, bucket_ts)
) WITHOUT ROWID;

CREATE INDEX idx_candle_lookup ON candle(subject, timeframe, bucket_ts);
```

* Empty intervals are recorded, not skipped: a candle with `volume_usd = 0` and `close` equal to the previous
  close is the evidence that makes `inactivity_24h` computable (spec §7.4). A *missing* row means "not
  retrieved", which is a different fact and is surfaced as `GAP`.
* `is_closed = 0` rows are the current, still-forming bucket. They are writable; closed rows are written with
  `INSERT ... ON CONFLICT DO NOTHING` (see §6, rule I3).
* `subject` is deliberately not an FK: it is polymorphic across two parents, which SQLite cannot express. The
  M0 invariant test asserts `subject` resolves in `token` or `pool` according to `series_scope`.

### 4.5 Metric verdicts

```sql
CREATE TABLE metric (
  mint         TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  metric       TEXT NOT NULL CHECK (metric IN
                 ('price_change','volume_decay','inactivity_24h',
                  'intraday_range','volatility','max_drawdown','time_to_peak')),
  horizon      TEXT NOT NULL DEFAULT '' CHECK (horizon IN ('','1h','6h','24h','7d')),
  status       TEXT NOT NULL CHECK (status IN
                 ('COMPUTED','NOT_YET_ELAPSED','INSUFFICIENT_WINDOW','GAP',
                  'UNAVAILABLE','UNDEFINED_BASIS','NOT_COMPUTABLE_NO_DAY1_VOLUME')),
  value        REAL,                             -- ratio; NULL unless COMPUTED
  series_scope TEXT CHECK (series_scope IN ('token','pool')),
  bucket_ts    INTEGER,                          -- source timestamp of the measurement point
  computed_at  INTEGER NOT NULL,
  retrieved_at INTEGER,                          -- latest source read behind this verdict
  run_id       TEXT REFERENCES ingest_run(run_id),
  note         TEXT,
  PRIMARY KEY (mint, metric, horizon),
  CHECK ((metric = 'price_change') = (horizon IN ('1h','6h','24h','7d'))),
  CHECK (status = 'COMPUTED' OR value IS NULL),
  CHECK (status <> 'COMPUTED' OR (value IS NOT NULL AND bucket_ts IS NOT NULL))
);

CREATE INDEX idx_metric_status ON metric(metric, horizon, status);
```

The two `CHECK`s encode the two rules that matter most: **no value without `COMPUTED`** and **no `COMPUTED`
without a value and a source timestamp**. A metric row for `volume_decay` carries `horizon=''` and
`series_scope='pool'`; a `price_change` row carries `series_scope` per the mismatch gate (spec §7.6).

### 4.6 Metric components (auditability)

```sql
CREATE TABLE metric_component (
  mint      TEXT NOT NULL,
  metric    TEXT NOT NULL,
  horizon   TEXT NOT NULL DEFAULT '',
  name      TEXT NOT NULL CHECK (name IN
              ('entry','target','v0_partial','v1','v7','v30',
               'zero_buckets','observed_buckets','expected_buckets',
               'high','low','returns','mean_return','peak','trough','window_seconds')),
  value     REAL NOT NULL,                       -- counts are stored as REAL for one column type
  bucket_ts INTEGER,
  PRIMARY KEY (mint, metric, horizon, name),
  FOREIGN KEY (mint, metric, horizon) REFERENCES metric(mint, metric, horizon) ON DELETE CASCADE
) WITHOUT ROWID;
```

`entry` and `target` are the two prices behind a `price_change`; `v0_partial/v1/v7/v30` are the daily volumes
behind `volume_decay`; the three bucket counts are the denominator audit for `inactivity_24h`. Keeping them
typed by `name` means a new component is a `CHECK` change, not a table change.

### 4.5b Candle-derived metrics (migration 0003, P1)

Migration 0003 adds four metrics that read the `candle` rows the observe job already stores. They add **no
endpoint, no request and no credit**. All four carry `horizon = ''` and take their `series_scope` from the
same mismatch gate as `price_change`, so a token whose pool series disagrees with its token series keeps one
consistent price source.

| Metric | Value | Unit | Window |
|---|---|---|---|
| `intraday_range` | `(max(high) - min(low)) / entry_open` | ratio | `[B(t0), B(t0) + 24h)` — 24 buckets |
| `volatility` | population standard deviation of hourly log returns, **not annualised** | ratio | `[B(t0), B(t0) + 24h)` — 24 closes, 23 returns |
| `max_drawdown` | smallest `close / running_peak - 1`, negative or zero | ratio | `[B(t0), B(t0) + 7d)` — 168 closed buckets |
| `time_to_peak` | `bucket_ts(argmax(close)) - t0`, floored at 0 | seconds | `[B(t0), B(t0) + 7d)` — 168 closed buckets |

Every window is **half-open**: it holds bucket starts `B(t0) + 0h … B(t0) + (span - 1h)`. The
half-open rule is what keeps the counts exact: a bucket that starts at `B(t0) + 24h` belongs to day
2, and one that starts at `B(t0) + 7d` belongs to day 8. Including either would give 25 and 169
buckets respectively, and would change volatility by adding a return.

New components: `high`, `low` (`intraday_range`); `returns`, `mean_return` (`volatility`); `peak`, `trough`
(`max_drawdown`, `time_to_peak`); `window_seconds` (both extremum metrics). `observed_buckets` and
`expected_buckets` keep their meaning and are written by all four, so every value can be reconciled against
the buckets it should have seen (invariant **I10**).

Minimums and statuses:

| Condition | Status |
|---|---|
| first day not yet closed (`now < B(t0) + 24h`, the last bucket's close) | `NOT_YET_ELAPSED` (range, volatility) |
| fewer than 12 closed hourly buckets | `INSUFFICIENT_WINDOW` (drawdown, time-to-peak) |
| fewer than 90% of the expected buckets present | `GAP` |
| fewer than 90% of the 23 expected hourly log returns | `GAP` (a hole breaks the return that spans it) |
| request failed / empty series | `UNAVAILABLE` |
| entry open missing | `UNAVAILABLE`; entry `<= 1e-8` | `UNDEFINED_BASIS` (range only) |

SQLite cannot alter a `CHECK`, so the migration rebuilds `metric` and `metric_component` inside the migration
transaction: the old tables are renamed, the new ones created with the wider lists, every row copied, the old
tables dropped and the two views recreated. Widening an enumeration is the only change; every value rule
(`COMPUTED` ⟺ value and bucket) is copied unchanged.

### 4.7 Token flags

```sql
CREATE TABLE token_flag (
  mint          TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  flag          TEXT NOT NULL CHECK (flag IN
                  ('series_mismatch','pool_list_truncated','entry_partial_bucket',
                   'migration_detected','discovery_excluded')),
  detail        TEXT,
  first_seen_at INTEGER NOT NULL,
  last_seen_at  INTEGER NOT NULL,
  PRIMARY KEY (mint, flag)
) WITHOUT ROWID;
```

Flags are additive facts about a token, not columns, so they are never lost by a partial update and the UI can
render them without a migration. `entry_partial_bucket` is a token-level property of the launch hour (spec
§7.2), `pool_list_truncated` comes from the 80-pool page cap seen in Phase 1, `migration_detected` is set from
`launchpad_details` and is **a flag, never a metric**.

### 4.8 Cohort cells

```sql
CREATE TABLE cohort_cell (
  cell_key     TEXT PRIMARY KEY,                 -- '<horizon>|<launch_day>|<dex>|<quote_class>'
  horizon      TEXT NOT NULL CHECK (horizon IN ('1h','6h','24h','7d')),
  launch_day   TEXT NOT NULL,                    -- anchor day: exact date, UTC Monday, or 'YYYY-MM-01'
  dex          TEXT NOT NULL,                    -- '*' when the dimension was dropped
  quote_class  TEXT NOT NULL,                    -- '*' when the dimension was dropped
  level        TEXT NOT NULL CHECK (level IN ('EXACT','DROP_DEX','DROP_QUOTE','WEEK','MONTH')),
  window_start TEXT,                             -- actual bounds for WEEK/MONTH widening
  window_end   TEXT,
  n_peers      INTEGER NOT NULL CHECK (n_peers >= 0),
  n_computed   INTEGER NOT NULL CHECK (n_computed >= 0),
  status       TEXT NOT NULL CHECK (status IN ('COMPUTED','INSUFFICIENT_SAMPLE','ACCUMULATING')),
  p25       REAL,
  p50       REAL,
  p75       REAL,
  p90       REAL,
  min_value REAL,
  max_value REAL,
  excluded_by_status TEXT CHECK (excluded_by_status IS NULL OR json_valid(excluded_by_status)),
  computed_at  INTEGER NOT NULL
);

CREATE INDEX idx_cohort_lookup ON cohort_cell(horizon, launch_day, dex, quote_class);
```

Only cells a target has actually needed are materialized — the ladder is evaluated per request and upserted,
so the table grows with *demand*, not with the 6-dimension cross product. `p*` are `NULL` when
`status <> 'COMPUTED'`, which is how AC9 is satisfied structurally rather than by a display rule.

### 4.8b Cohort snapshots (migration 0002, M6)

`cohort_cell` holds a distribution; it has no subject column and no percentile column, so it cannot
record *"this token ranked at p = 0.83 in this cell at 19:00"*. M6 must persist that comparison to
make a benchmark auditable after the fact, so migration 0002 adds one table. It does not alter
`cohort_cell`, which keeps its approved shape and keeps caching the distribution.

A snapshot **freezes** the benchmark it was ranked against (level, window, peer counts, quartiles).
`cohort_cell` is upserted in place, so a row that only pointed at it would silently change meaning
when new peers arrived. `snapshot_at` is the UTC hour of the run, so re-running the same clock
rewrites the same rows (`PRIMARY KEY (mint, horizon, snapshot_at)`) instead of appending duplicates.

```sql
CREATE TABLE cohort_snapshot (
  mint           TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  horizon        TEXT NOT NULL CHECK (horizon IN ('1h','6h','24h','7d')),
  snapshot_at    INTEGER NOT NULL,               -- UTC hour the snapshot describes
  cell_key       TEXT NOT NULL,                  -- '<horizon>|<launch_day>|<dex>|<quote_class>'
  level          TEXT NOT NULL CHECK (level IN ('EXACT','DROP_DEX','DROP_QUOTE','WEEK','MONTH')),
  window_start   TEXT,
  window_end     TEXT,
  age_bucket     TEXT NOT NULL CHECK (age_bucket IN
                   ('<1h','1-6h','6-24h','1-3d','3-7d','7-30d','>30d')),
  n_peers        INTEGER NOT NULL CHECK (n_peers >= 0),      -- matched, subject excluded
  n_computed     INTEGER NOT NULL CHECK (n_computed >= 0),   -- of those, in the distribution
  peers_required INTEGER NOT NULL CHECK (peers_required > 0),
  status         TEXT NOT NULL CHECK (status IN ('COMPUTED','INSUFFICIENT_SAMPLE','ACCUMULATING')),
  value          REAL NOT NULL,                  -- the subject's own COMPUTED value
  percentile     REAL CHECK (percentile IS NULL OR (percentile >= 0 AND percentile <= 1)),
  rank_less      INTEGER CHECK (rank_less IS NULL OR rank_less >= 0),
  rank_equal     INTEGER CHECK (rank_equal IS NULL OR rank_equal >= 0),
  p25            REAL,
  p50            REAL,
  p75            REAL,
  p90            REAL,
  min_value      REAL,
  max_value      REAL,
  excluded_by_status TEXT CHECK (excluded_by_status IS NULL OR json_valid(excluded_by_status)),
  run_id         TEXT NOT NULL REFERENCES ingest_run(run_id),
  computed_at    INTEGER NOT NULL,
  PRIMARY KEY (mint, horizon, snapshot_at),
  CHECK (n_computed <= n_peers),
  CHECK ((status = 'COMPUTED') = (percentile IS NOT NULL)),
  CHECK ((status = 'COMPUTED') = (p50 IS NOT NULL)),
  CHECK (status = 'COMPUTED' OR
         (p25 IS NULL AND p75 IS NULL AND p90 IS NULL AND min_value IS NULL AND max_value IS NULL))
) WITHOUT ROWID;

CREATE INDEX idx_cohort_snapshot_lookup ON cohort_snapshot(horizon, snapshot_at);
```

`n_peers` counts launches that exist in the cell but are not the subject; `n_computed` counts those
whose metric is `COMPUTED` and therefore form the distribution. The difference is exactly the
`excluded_by_status` total, so a reader can reconcile every row without the source data.

Two further notes. `age_bucket` is recorded for reporting; it is **not** an extra matching key —
bucket edges would split a valid single-day cohort, and age equivalence already comes from the shared
`launch_day` plus a metric measured at exactly `t0 + h`. `>30d` is the overflow label for subjects
older than the six §6.1 buckets.

### 4.9 HTTP cache and API ledger

```sql
CREATE TABLE http_cache (
  cache_key  TEXT PRIMARY KEY,                   -- sha256(endpoint | path | canonical query)
  endpoint   TEXT NOT NULL,
  path       TEXT NOT NULL,
  params     TEXT NOT NULL,
  http_status INTEGER NOT NULL,
  body       TEXT NOT NULL,
  body_bytes INTEGER NOT NULL,
  immutable  INTEGER NOT NULL DEFAULT 0 CHECK (immutable IN (0,1)),
  fetched_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
) WITHOUT ROWID;

CREATE INDEX idx_cache_expiry ON http_cache(expires_at);

CREATE TABLE api_request (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id          TEXT REFERENCES ingest_run(run_id),
  endpoint        TEXT NOT NULL,                 -- allowlist key, e.g. 'token_ohlcv'
  path            TEXT NOT NULL,                 -- the concrete path requested
  http_status     INTEGER,
  latency_ms      INTEGER,
  attempt         INTEGER NOT NULL DEFAULT 1,
  cache_hit       INTEGER NOT NULL DEFAULT 0 CHECK (cache_hit IN (0,1)),
  credits_assumed INTEGER NOT NULL DEFAULT 1,    -- the conservative 1:1 assumption (spec §11.2)
  requested_at    INTEGER NOT NULL,
  error           TEXT
);

CREATE INDEX idx_api_request_time   ON api_request(requested_at);
CREATE INDEX idx_api_request_status ON api_request(http_status, requested_at);
```

`api_request` is append-only and is the *only* place the budget guard counts from: calls per hour/day are
`SELECT count(*)` over a time window, not a counter that can drift. `immutable=1` marks a response whose
every bucket has closed, so it is never refetched (AC16).

### 4.10 Read views

```sql
CREATE VIEW v_launch_summary AS
SELECT
  t.mint,
  t.symbol,
  t.launch_ts,
  t.launch_day,
  t.state,
  t.identity_confidence,
  t.canonical_pool,
  p.dex,
  p.quote_class,
  MAX(CASE WHEN m.horizon = '1h'  THEN m.status END) AS s_1h,
  MAX(CASE WHEN m.horizon = '1h'  THEN m.value  END) AS v_1h,
  MAX(CASE WHEN m.horizon = '6h'  THEN m.status END) AS s_6h,
  MAX(CASE WHEN m.horizon = '6h'  THEN m.value  END) AS v_6h,
  MAX(CASE WHEN m.horizon = '24h' THEN m.status END) AS s_24h,
  MAX(CASE WHEN m.horizon = '24h' THEN m.value  END) AS v_24h,
  MAX(CASE WHEN m.horizon = '7d'  THEN m.status END) AS s_7d,
  MAX(CASE WHEN m.horizon = '7d'  THEN m.value  END) AS v_7d
FROM token t
LEFT JOIN pool   p ON p.address = t.canonical_pool
LEFT JOIN metric m ON m.mint = t.mint AND m.metric = 'price_change'
GROUP BY t.mint;

CREATE VIEW v_volume AS
SELECT
  mint,
  MAX(CASE WHEN name = 'v0_partial' THEN value END) AS v0_partial,
  MAX(CASE WHEN name = 'v1'         THEN value END) AS v1,
  MAX(CASE WHEN name = 'v7'         THEN value END) AS v7,
  MAX(CASE WHEN name = 'v30'        THEN value END) AS v30,
  MAX(CASE WHEN name = 'v1'         THEN bucket_ts END) AS day1_bucket_ts
FROM metric_component
WHERE metric = 'volume_decay'
GROUP BY mint;
```

`v_launch_summary` serves `/v1/launches` and `/v1/stats` in one query per page; `v_volume` replaces the
drafted `volume_summary` table.

### 4.11 Budget guard views

```sql
CREATE VIEW v_api_budget AS
SELECT
  (SELECT count(*) FROM api_request
     WHERE cache_hit = 0 AND requested_at >= strftime('%s','now') - 3600)  AS calls_last_hour,
  (SELECT count(*) FROM api_request
     WHERE cache_hit = 0 AND requested_at >= strftime('%s','now') - 86400) AS calls_last_day,
  (SELECT count(*) FROM api_request
     WHERE http_status = 429 AND requested_at >= strftime('%s','now') - 3600) AS rate_limited_last_hour;
```

### 4.12 Forward observations (migration 0004, P2)

Two append-only tables record what the list feeds already return, at the moment they return it.
They add no endpoint, no request and no credit. The write happens in `discover` and `resolve`,
from the same body that produced the pool row.

```sql
CREATE TABLE pool_flow_snapshot (
  pool_address    TEXT NOT NULL REFERENCES pool(address) ON DELETE CASCADE,
  observed_ts     INTEGER NOT NULL,
  window          TEXT NOT NULL CHECK (window IN ('m5','m15','m30','h1','h6','h24')),
  buys            INTEGER CHECK (buys IS NULL OR buys >= 0),
  sells           INTEGER CHECK (sells IS NULL OR sells >= 0),
  buyers          INTEGER CHECK (buyers IS NULL OR buyers >= 0),
  sellers         INTEGER CHECK (sellers IS NULL OR sellers >= 0),
  unique_traders  INTEGER CHECK (unique_traders IS NULL OR unique_traders >= 0),
  volume_usd      REAL CHECK (volume_usd IS NULL OR volume_usd >= 0),
  fdv_usd         REAL CHECK (fdv_usd IS NULL OR fdv_usd >= 0),
  market_cap_usd  REAL CHECK (market_cap_usd IS NULL OR market_cap_usd >= 0),
  base_price_usd  REAL CHECK (base_price_usd IS NULL OR base_price_usd >= 0),
  source          TEXT NOT NULL,
  retrieved_at    INTEGER NOT NULL,
  PRIMARY KEY (pool_address, observed_ts, window)
) WITHOUT ROWID;

CREATE INDEX idx_pool_flow_lookup ON pool_flow_snapshot(pool_address, observed_ts);

CREATE TABLE pool_reserve (
  pool_address  TEXT NOT NULL REFERENCES pool(address) ON DELETE CASCADE,
  observed_ts   INTEGER NOT NULL,
  reserve_usd   REAL NOT NULL CHECK (reserve_usd >= 0),
  source        TEXT NOT NULL,
  retrieved_at  INTEGER NOT NULL,
  PRIMARY KEY (pool_address, observed_ts)
) WITHOUT ROWID;

CREATE INDEX idx_pool_reserve_lookup ON pool_reserve(pool_address, observed_ts);
```

**One row is one rolling window, not one trade.** `observed_ts` is the instant the response body
was fetched, which is the instant the source's `m5…h24` windows end. `buys`/`sells` are counts
inside that window at that instant. They are never differenced into per-hour trades, never
attributed to the launch hour, and never called "launch-window" values. `source` names the feed
that produced the observation (`new_pools`, `megafilter`, `trending_pools`, `token_pools`).

**Dedupe.** `(pool_address, observed_ts, window)` and `(pool_address, observed_ts)` are the
natural keys. A cache hit, a retry or a rerun that processes the same cached body reuses the same
`observed_ts`, so `INSERT … ON CONFLICT DO NOTHING` appends nothing. `retrieved_at` is our write
clock and is separate from the observation clock (R11).

**No value, no row.** A window whose counters and volume are all absent is not written; a
malformed or negative field stays `NULL`, never `0`. `reserve_usd` is `NOT NULL`, so a body with
no reserve produces no reserve row.

**Retention.** Flow rows keep `FLOW_RETENTION_DAYS` (default 14) and reserve rows keep
`RESERVE_RETENTION_DAYS` (default 90), measured on `observed_ts`. Pruning is explicit:
`python -m backend.jobs.flow --prune`; no job deletes on its own. Both tables are included in a
backup and a restore automatically, because the backup is a whole-database copy.

---

## 5. Natural keys and idempotency

| Table | Natural key | Upsert behaviour | Re-run effect |
|---|---|---|---|
| `token` | `mint` | `ON CONFLICT(mint) DO UPDATE` on mutable display fields; `launch_ts` only ever decreases | 0 new rows |
| `pool` | `address` | update dex/quote/relation/reserve snapshot | 0 new rows |
| `candle` | `(series_scope, subject, timeframe, bucket_ts)` | `DO NOTHING` when `is_closed=1`, `DO UPDATE` when `0` | 0 rows changed for closed buckets |
| `metric` | `(mint, metric, horizon)` | `DO UPDATE` all derived columns | same values, new `computed_at` |
| `metric_component` | `(mint, metric, horizon, name)` | `DO UPDATE` value | same values |
| `token_flag` | `(mint, flag)` | `DO UPDATE last_seen_at`, keep `first_seen_at` | `first_seen_at` stable |
| `cohort_cell` | `cell_key` | `DO UPDATE` | same values |
| `http_cache` | `cache_key` | `DO NOTHING` when `immutable=1` | 0 network calls, 0 writes |
| `pool_flow_snapshot` | `(pool_address, observed_ts, window)` | `DO NOTHING` | 0 new rows for the same body |
| `pool_reserve` | `(pool_address, observed_ts)` | `DO NOTHING` | 0 new rows for the same body |
| `api_request` | none (append-only) | insert | grows: it is a log. AC16 is verified on `cache_hit=0` count, not on this table's size |
| `ingest_run` | `run_id` (deterministic per job+window) | insert, then close | new run row, same data |

Deterministic `run_id` (`<job>-<window_start_iso>-<hash8>`), so a job that dies mid-run can be re-entered and
its run row reused instead of double-counted.

---

## 6. Invariants (each one is a test, not a convention)

* **I1** Every `metric.mint` exists in `token`, and `token.state <> 'EXCLUDED'` for any `COMPUTED` metric.
* **I2** `metric.value IS NULL` for every row whose `status <> 'COMPUTED'`.
* **I3** A closed candle never changes: `UPDATE candle SET close=...` where `is_closed=1` raises (trigger in
  M1, or rejected by the writer repository layer; asserted by a test that attempts it).
* **I4** Exactly one `pool.relation='canonical'` per resolvable mint, and it is the earliest `created_ts`
  (ties → lexicographically smallest address, a deterministic rule the spec fixes).
* **I5** `token.canonical_pool` points at a pool with `relation='canonical'` and the same `mint`.
* **I6** No code path reads `pool.reserve_usd_current` outside display serialization (static check, AC14).
* **I7** `candle.subject` resolves according to `series_scope`.
* **I8** `cohort_cell.p50 IS NULL` when `status <> 'COMPUTED'`.
* **I9** For every `COMPUTED` `inactivity_24h`, `observed_buckets` and `expected_buckets` components exist
  (AC7).
* **I10** For every `COMPUTED` `intraday_range`, `volatility`, `max_drawdown` or `time_to_peak`,
  `observed_buckets` and `expected_buckets` exist, so the coverage behind the number stays auditable.

---

## 7. Lifecycle state machine

```
                    discover
                       │
                       ▼
                 ┌───────────┐   resolve: mint+pools+canonical
                 │ DISCOVERED├──────────────┐
                 └─────┬─────┘              │
                       │ exclusion rule     ▼
                       │              ┌───────────┐
                       ▼              │ RESOLVED  │
                 ┌───────────┐        └─────┬─────┘
                 │ EXCLUDED  │              │ first observe success
                 └───────────┘              ▼
                                      ┌───────────┐
                                      │ OBSERVING │◄── hourly until age 8d
                                      └─────┬─────┘
                                            │ freeze_mature (age >= 8d)
                                            ▼
                                      ┌───────────┐
                                      │  FROZEN   │  final 7d + decay; no more calls
                                      └───────────┘
```

| Transition | Guard | Writes |
|---|---|---|
| → `DISCOVERED` | pool's base mint not seen | `token` upsert, `pool(relation='unknown')` |
| `DISCOVERED` → `EXCLUDED` | `other_exclusion` (majors pair, stable/stable, duplicate pool) | `pool.relation='excluded'`, `category`, `exclusion_reason`; token row retained for audit, never scored |
| `DISCOVERED` → `RESOLVED` | `tokens/{mint}/pools` succeeded, canonical chosen | `canonical_pool`, `identity_confidence`, pool relations, counts |
| `RESOLVED` → `OBSERVING` | first `observe` completed for the token (any status) | `first_observed_at`, `observation_count=1` |
| `OBSERVING` → `OBSERVING` | hourly | `last_observed_at`, `observation_count += 1`, candles, metrics |
| `OBSERVING` → `FROZEN` | `now >= launch_ts + 8d` and the 7d metric is terminal (`COMPUTED` or a permanent status) | `frozen_at`; token excluded from the observe work list |
| any → `EXCLUDED` | manual/heuristic quarantine (e.g. pool deleted) | reason recorded; metrics marked `UNAVAILABLE` |

`FROZEN` is terminal for acquisition but not for cohorts: frozen tokens remain peers forever, which is the
whole point of the accumulator. `EXCLUDED` tokens are never peers.

---

## 8. Storage rules for derived data

| Rule | Detail |
|---|---|
| Store the verdict, recompute on demand | `metric` and `cohort_cell` are caches. A schema change to a formula is a `DELETE FROM metric` + re-derive, not a migration. |
| Never store a percentage | ratios only; `× 100` happens in the serializer. The 7d "percent" in the UI is `value * 100` at the edge. |
| Never store a peer list | `cohort_cell` stores the distribution (n, quartiles, min/max). The peer rows are re-derived by query so membership cannot go stale relative to a later correction. |
| Store the window that produced the value | `bucket_ts` on `metric` and `day1_bucket_ts` in `v_volume` make a stale number detectable: if `bucket_ts` is older than the token's latest candle, the metric is due for recompute. |
| Counts as `REAL` | `observed_buckets` etc. live in `metric_component.value`; they are integral in practice, which the API casts. |

---

## 9. Size, retention, pruning

Assumptions from Phase 1: a launch token is observed for 8 days; a run costs 3 calls and yields ≤ 8×24 = 192
hourly candles (token) + 192 (pool) + 9 daily (pool).

| Table | Rows per token | Growth at 300 new launches/day | 90-day size |
|---|---|---|---|
| `candle` | ~393 | ~118k/day | ~1.05M rows, ~90 MB |
| `metric` | 10 (4 horizons + decay + inactivity + 4 candle-derived) | 3k/day | ~270k rows, ~30 MB |
| `metric_component` | ≤ 20 | 6k/day | ~540k rows, ~45 MB |
| `api_request` | 3 per hour × 192h ≈ 576 | ~173k/day | **~15.5M rows, ~1.5 GB** |
| `http_cache` | bodies for closed buckets | ~500/day | pruned at 7d, ~< 200 MB |
| `cohort_cell` | demand-driven | ~50/day | ~5k rows |

The ledger dominates. Mitigations, in order of preference:

1. **Roll the ledger, keep the counts.** `cleanup` aggregates `api_request` older than 14 days into
   `ingest_run.counters` (already stored per run) and deletes the individual rows. The budget guard only needs
   1h/1d windows; historical reconciliation needs per-day totals, which the run rows already hold.
2. Keep `http_cache` at 7 days (`cleanup` deletes `expires_at < now`), never prune `immutable` rows that a
   *recent* metric still references — the reference is by candle, so it is safe to drop them after 7 days.
3. `VACUUM` monthly, off-peak, in the `cleanup` job (WAL, so readers are unaffected).

Expected steady state after pruning: **< 500 MB**, comfortably inside a 1 GB Fly volume. If the ledger roll is
deferred (it is the only non-essential piece), the volume must grow to 3 GB — a cost decision, not a
correctness one.

---

## 10. Backup and rebuild

* Nightly `sqlite3 .backup` to the same volume, keep 3 (cheap, atomic, no lock on readers).
* `candle` is re-fetchable while the key is valid; `metric`/`cohort_cell` are fully recomputable. The only
  irreplaceable data is `token`/`pool`/`candle` history older than the 6-month API window — hence the backup,
  and hence `freeze_mature` being idempotent (a restored DB re-freezes without new calls).
* Restore drill is part of M8: copy backup to a scratch path, point the app at it with `--read-only`, assert
  `/v1/stats` matches.

---

## 11. Migration path (post-MVP)

The schema is chosen so that a move to Postgres is mechanical:

| SQLite | Postgres | Note |
|---|---|---|
| `TEXT` epoch `INTEGER` | `TIMESTAMPTZ` generated from `to_timestamp(launch_ts)` | or keep bigint; both work |
| `REAL` | `DOUBLE PRECISION` | no precision change needed for these magnitudes |
| `WITHOUT ROWID` | plain table | no semantic difference |
| `INSERT ... ON CONFLICT` | identical syntax | none |
| `PRAGMA journal_mode=WAL` | removed | single-writer constraint becomes MVCC |
| `json_valid()` checks | `jsonb` + `CHECK (jsonb_typeof(...))` | |
| `v_launch_summary` | unchanged, one CTE | |

Two things do *not* port and must be revisited: the single-writer assumption (the budget guard's counted
`count(*)` becomes safe under concurrency, but the observe job's work-list query needs `FOR UPDATE SKIP
LOCKED`), and the in-process scheduler (needs an external scheduler or advisory lock). Neither is needed at
MVP scale: 300 tokens/day is well under SQLite's write capacity, and one process is the only writer.

---

## 12. What is deliberately absent

| Absent | Why |
|---|---|
| historical liquidity / `liquidity_events` | Phase 0 `[BLOCKER]`: no historical reserve series; `liquidity_events` 400s. `reserve_usd_current` is a labelled snapshot. |
| buy/sell counts | not returned by the allowlisted OHLCV endpoints (Phase 0). |
| `holder` tables | out of MVP scope, and unverifiable historically. |
| accounts, sessions, alerts | no accounts in the MVP (spec §1.2). |
| `token_symbol` uniqueness | forbid it structurally: the column is not unique and never joins. |
| price in SOL | quote conversion adds a series and a failure mode; out of scope. |
| 7d percentile storage per token | it is a cohort query, not a token fact (spec §6.4). |
