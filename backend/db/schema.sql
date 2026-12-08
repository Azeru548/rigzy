-- Rigzy schema, migration 0001 (M0).
-- Single source of DDL. Mirrors research/PHASE_2_DATA_MODEL.md §4 exactly; the
-- test suite (backend/tests/test_schema.py) parses the research document and fails
-- if any table, index or view differs, so this file must never drift from it.

CREATE TABLE schema_migration (
  version    INTEGER PRIMARY KEY,
  name       TEXT NOT NULL,
  applied_at INTEGER NOT NULL
);

CREATE TABLE ingest_run (
  run_id      TEXT PRIMARY KEY,
  job         TEXT NOT NULL CHECK (job IN
                ('discover','resolve','observe','freeze_mature','cohort_snapshot','cleanup')),
  started_at  INTEGER NOT NULL,
  finished_at INTEGER,
  outcome     TEXT NOT NULL DEFAULT 'running'
                CHECK (outcome IN ('running','ok','partial','failed')),
  counters    TEXT NOT NULL DEFAULT '{}'
                CHECK (json_valid(counters)),
  error       TEXT
);

CREATE TABLE token (
  mint                TEXT PRIMARY KEY,
  symbol              TEXT,
  name                TEXT,
  launch_ts           INTEGER NOT NULL,
  launch_day          TEXT NOT NULL,
  canonical_pool      TEXT,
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
CREATE INDEX idx_token_observe    ON token(state, launch_ts);
CREATE INDEX idx_token_latest     ON token(first_observed_at DESC);

CREATE TABLE pool (
  address             TEXT PRIMARY KEY,
  mint                TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  dex                 TEXT NOT NULL,
  quote_mint          TEXT,
  quote_symbol        TEXT,
  quote_class         TEXT NOT NULL DEFAULT 'OTHER'
                        CHECK (quote_class IN ('SOL','STABLE','OTHER')),
  created_ts          INTEGER NOT NULL,
  relation            TEXT NOT NULL DEFAULT 'unknown'
                        CHECK (relation IN ('canonical','sibling','expansion','unknown','excluded')),
  relation_reason     TEXT,
  category            TEXT
                        CHECK (category IN ('candidate','major_asset_pair','other_exclusion','duplicate_pool')),
  exclusion_reason    TEXT,
  reserve_usd_current REAL,
  reserve_usd_at      INTEGER,
  page_index          INTEGER,
  first_seen_at       INTEGER NOT NULL,
  updated_at          INTEGER NOT NULL
);

CREATE INDEX idx_pool_mint_created ON pool(mint, created_ts);
CREATE INDEX idx_pool_relation     ON pool(mint, relation);

CREATE TABLE candle (
  series_scope TEXT NOT NULL CHECK (series_scope IN ('token','pool')),
  subject      TEXT NOT NULL,
  timeframe    TEXT NOT NULL CHECK (timeframe IN ('hour','day')),
  bucket_ts    INTEGER NOT NULL,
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

CREATE TABLE metric (
  mint         TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  metric       TEXT NOT NULL CHECK (metric IN ('price_change','volume_decay','inactivity_24h')),
  horizon      TEXT NOT NULL DEFAULT '' CHECK (horizon IN ('','1h','6h','24h','7d')),
  status       TEXT NOT NULL CHECK (status IN
                 ('COMPUTED','NOT_YET_ELAPSED','INSUFFICIENT_WINDOW','GAP',
                  'UNAVAILABLE','UNDEFINED_BASIS','NOT_COMPUTABLE_NO_DAY1_VOLUME')),
  value        REAL,
  series_scope TEXT CHECK (series_scope IN ('token','pool')),
  bucket_ts    INTEGER,
  computed_at  INTEGER NOT NULL,
  retrieved_at INTEGER,
  run_id       TEXT REFERENCES ingest_run(run_id),
  note         TEXT,
  PRIMARY KEY (mint, metric, horizon),
  CHECK ((metric = 'price_change') = (horizon IN ('1h','6h','24h','7d'))),
  CHECK (status = 'COMPUTED' OR value IS NULL),
  CHECK (status <> 'COMPUTED' OR (value IS NOT NULL AND bucket_ts IS NOT NULL))
);

CREATE INDEX idx_metric_status ON metric(metric, horizon, status);

CREATE TABLE metric_component (
  mint      TEXT NOT NULL,
  metric    TEXT NOT NULL,
  horizon   TEXT NOT NULL DEFAULT '',
  name      TEXT NOT NULL CHECK (name IN
              ('entry','target','v0_partial','v1','v7','v30',
               'zero_buckets','observed_buckets','expected_buckets')),
  value     REAL NOT NULL,
  bucket_ts INTEGER,
  PRIMARY KEY (mint, metric, horizon, name),
  FOREIGN KEY (mint, metric, horizon) REFERENCES metric(mint, metric, horizon) ON DELETE CASCADE
) WITHOUT ROWID;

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

CREATE TABLE cohort_cell (
  cell_key     TEXT PRIMARY KEY,
  horizon      TEXT NOT NULL CHECK (horizon IN ('1h','6h','24h','7d')),
  launch_day   TEXT NOT NULL,
  dex          TEXT NOT NULL,
  quote_class  TEXT NOT NULL,
  level        TEXT NOT NULL CHECK (level IN ('EXACT','DROP_DEX','DROP_QUOTE','WEEK','MONTH')),
  window_start TEXT,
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

CREATE TABLE http_cache (
  cache_key  TEXT PRIMARY KEY,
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
  endpoint        TEXT NOT NULL,
  path            TEXT NOT NULL,
  http_status     INTEGER,
  latency_ms      INTEGER,
  attempt         INTEGER NOT NULL DEFAULT 1,
  cache_hit       INTEGER NOT NULL DEFAULT 0 CHECK (cache_hit IN (0,1)),
  credits_assumed INTEGER NOT NULL DEFAULT 1,
  requested_at    INTEGER NOT NULL,
  error           TEXT
);

CREATE INDEX idx_api_request_time   ON api_request(requested_at);
CREATE INDEX idx_api_request_status ON api_request(http_status, requested_at);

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

CREATE VIEW v_api_budget AS
SELECT
  (SELECT count(*) FROM api_request
     WHERE cache_hit = 0 AND requested_at >= strftime('%s','now') - 3600)  AS calls_last_hour,
  (SELECT count(*) FROM api_request
     WHERE cache_hit = 0 AND requested_at >= strftime('%s','now') - 86400) AS calls_last_day,
  (SELECT count(*) FROM api_request
     WHERE http_status = 429 AND requested_at >= strftime('%s','now') - 3600) AS rate_limited_last_hour;
