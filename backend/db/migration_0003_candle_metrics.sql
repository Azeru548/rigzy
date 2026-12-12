-- Rigzy migration 0003 (P1): candle-derived analytics.
--
-- WHY A REBUILD. `metric.metric` and `metric_component.name` are CHECK lists, and SQLite cannot
-- alter a CHECK constraint. Adding `intraday_range`, `volatility`, `max_drawdown` and
-- `time_to_peak` (plus the components `high`, `low`, `returns`, `mean_return`, `peak`, `trough`,
-- `window_seconds`) therefore needs a table rebuild inside the migration transaction.
--
-- WHY RENAME THE OLD TABLE, NOT THE NEW ONE. SQLite rewrites the CREATE statement when a table is
-- renamed, quoting the new name. Renaming the *new* table would leave `CREATE TABLE "metric"` in
-- `sqlite_master`, which would no longer match the frozen DDL in the data-model document that
-- `test_schema.py` compares line for line. Renaming the *old* table leaves the two new tables
-- created by the text below, so the final schema is exactly the documented schema.
--
-- ROW PRESERVATION. Every existing metric and component row is copied before the old tables are
-- dropped, so no verdict, provenance column or intermediate is lost. The CHECK rules that carry
-- the invariants (no value outside COMPUTED, no COMPUTED without value and bucket) are copied
-- unchanged: this migration widens two enumerations and nothing else.
--
-- VIEWS. `v_launch_summary` and `v_volume` name both tables. They are dropped first and recreated
-- at the end with their approved definitions, because SQLite would otherwise rewrite their text
-- during the rename and leave them pointing at the temporary table name.

DROP VIEW v_launch_summary;
DROP VIEW v_volume;

DROP INDEX idx_metric_status;

ALTER TABLE metric RENAME TO metric_old;
ALTER TABLE metric_component RENAME TO metric_component_old;

CREATE TABLE metric (
  mint         TEXT NOT NULL REFERENCES token(mint) ON DELETE CASCADE,
  metric       TEXT NOT NULL CHECK (metric IN
                 ('price_change','volume_decay','inactivity_24h',
                  'intraday_range','volatility','max_drawdown','time_to_peak')),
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

INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,
                    computed_at, retrieved_at, run_id, note)
SELECT mint, metric, horizon, status, value, series_scope, bucket_ts,
       computed_at, retrieved_at, run_id, note
FROM metric_old;

CREATE TABLE metric_component (
  mint      TEXT NOT NULL,
  metric    TEXT NOT NULL,
  horizon   TEXT NOT NULL DEFAULT '',
  name      TEXT NOT NULL CHECK (name IN
              ('entry','target','v0_partial','v1','v7','v30',
               'zero_buckets','observed_buckets','expected_buckets',
               'high','low','returns','mean_return','peak','trough','window_seconds')),
  value     REAL NOT NULL,
  bucket_ts INTEGER,
  PRIMARY KEY (mint, metric, horizon, name),
  FOREIGN KEY (mint, metric, horizon) REFERENCES metric(mint, metric, horizon) ON DELETE CASCADE
) WITHOUT ROWID;

INSERT INTO metric_component (mint, metric, horizon, name, value, bucket_ts)
SELECT mint, metric, horizon, name, value, bucket_ts
FROM metric_component_old;

DROP TABLE metric_component_old;
DROP TABLE metric_old;

CREATE INDEX idx_metric_status ON metric(metric, horizon, status);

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
