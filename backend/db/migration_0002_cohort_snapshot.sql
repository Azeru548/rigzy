-- Rigzy migration 0002 (M6): per-subject cohort snapshots.
--
-- WHY A NEW TABLE. Data-model §4.8 defined `cohort_cell`: one row per cell, holding the
-- distribution only. It has no subject column and no percentile column, so it cannot represent
-- "this token ranked at p = 0.83 in this cell as of this hour" — the result M6 must persist to
-- make a benchmark defensible after the fact. `cohort_cell` is kept exactly as approved and
-- still holds the cell distribution; `cohort_snapshot` holds one frozen comparison per
-- (mint, horizon, snapshot hour).
--
-- FREEZING. A snapshot copies the benchmark it was ranked against (level, window, peer counts,
-- quartiles). `cohort_cell` is upserted in place, so without the copy an old snapshot would
-- silently change meaning when new peers arrive. With it, every generation stays readable.
--
-- IDEMPOTENCY. `snapshot_at` is the UTC hour of the run, so re-running the same clock rewrites
-- the same rows with the same values instead of appending duplicates.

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
