"""Read-only queries for the M7 API.

Every SQL statement the API runs lives here (architecture §2), so the read path can be audited
in one place: no string interpolation, only named parameters, and no write statement at all.

Rows are returned as plain mappings. Turning them into the typed response models is the
router's job; this module never formats a value, so a status can never be lost on the way out.
"""

from __future__ import annotations

import sqlite3
from typing import Any

TOKEN_SQL = """
SELECT mint, symbol, name, launch_ts, launch_day, canonical_pool, canonical_source,
       identity_confidence, state, observation_count, first_observed_at, last_observed_at,
       frozen_at, created_at, updated_at
FROM token
WHERE mint = :mint
"""

POOL_SQL = """
SELECT address, mint, dex, quote_mint, quote_symbol, quote_class, created_ts, relation,
       reserve_usd_current, reserve_usd_at
FROM pool
WHERE address = :address
"""

POOL_COUNTS_SQL = """
SELECT relation, count(*) AS n
FROM pool
WHERE mint = :mint
GROUP BY relation
"""

METRICS_SQL = """
SELECT metric, horizon, status, value, series_scope, bucket_ts, computed_at, retrieved_at, note
FROM metric
WHERE mint = :mint
ORDER BY metric, horizon
"""

COMPONENTS_SQL = """
SELECT metric, horizon, name, value, bucket_ts
FROM metric_component
WHERE mint = :mint
"""

FLAGS_SQL = """
SELECT flag, detail, first_seen_at, last_seen_at
FROM token_flag
WHERE mint = :mint
ORDER BY flag
"""

#: The newest generation in which each horizon has a snapshot. An older horizon snapshot stays
#: visible when the newest run could not produce that horizon (e.g. a subject whose 1h value became
#: a GAP), and its own ``snapshot_at`` says how old it is.
LATEST_SNAPSHOTS_SQL = """
SELECT s.mint, s.horizon, s.snapshot_at, s.cell_key, s.level, s.window_start, s.window_end,
       s.age_bucket, s.n_peers, s.n_computed, s.peers_required, s.status, s.value, s.percentile,
       s.rank_less, s.rank_equal, s.p25, s.p50, s.p75, s.p90, s.min_value, s.max_value,
       s.excluded_by_status, s.computed_at
FROM cohort_snapshot s
WHERE s.mint = :mint
  AND s.snapshot_at = (
        SELECT max(x.snapshot_at) FROM cohort_snapshot x
        WHERE x.mint = s.mint AND x.horizon = s.horizon
      )
"""

LATEST_RUNS_SQL = """
SELECT job, run_id, started_at, finished_at, outcome
FROM (
  SELECT job, run_id, started_at, finished_at, outcome,
         ROW_NUMBER() OVER (PARTITION BY job ORDER BY started_at DESC, run_id DESC) AS rn
  FROM ingest_run
)
WHERE rn = 1
"""

LAST_SUCCESS_SQL = """
SELECT job, run_id, started_at, finished_at, outcome
FROM (
  SELECT job, run_id, started_at, finished_at, outcome,
         ROW_NUMBER() OVER (PARTITION BY job ORDER BY started_at DESC, run_id DESC) AS rn
  FROM ingest_run
  WHERE outcome = 'ok'
)
WHERE rn = 1
"""

LAST_COMPLETION_SQL = """
SELECT job, run_id, started_at, finished_at, outcome
FROM (
  SELECT job, run_id, started_at, finished_at, outcome,
         ROW_NUMBER() OVER (PARTITION BY job ORDER BY started_at DESC, run_id DESC) AS rn
  FROM ingest_run
  WHERE outcome IN ('ok', 'partial')
)
WHERE rn = 1
"""

RUN_OUTCOMES_SQL = """
SELECT job,
       sum(outcome = 'failed')  AS failed,
       sum(outcome = 'partial') AS partial
FROM ingest_run
WHERE started_at >= :since
GROUP BY job
"""

COUNTS_SQL = """
SELECT
  (SELECT count(*) FROM token)    AS tokens,
  (SELECT count(*) FROM metric)   AS metrics,
  (SELECT count(*) FROM cohort_snapshot) AS snapshots
"""


def _fetch_all(conn: sqlite3.Connection, sql: str, params: dict[str, Any]) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def token(conn: sqlite3.Connection, mint: str) -> dict | None:
    row = conn.execute(TOKEN_SQL, {"mint": mint}).fetchone()
    return dict(row) if row is not None else None


def pool(conn: sqlite3.Connection, address: str) -> dict | None:
    row = conn.execute(POOL_SQL, {"address": address}).fetchone()
    return dict(row) if row is not None else None


def pool_counts(conn: sqlite3.Connection, mint: str) -> dict[str, int]:
    return {row["relation"]: int(row["n"]) for row in conn.execute(POOL_COUNTS_SQL, {"mint": mint})}


def metrics(conn: sqlite3.Connection, mint: str) -> list[dict]:
    return _fetch_all(conn, METRICS_SQL, {"mint": mint})


def components(conn: sqlite3.Connection, mint: str) -> list[dict]:
    return _fetch_all(conn, COMPONENTS_SQL, {"mint": mint})


def flags(conn: sqlite3.Connection, mint: str) -> list[dict]:
    return _fetch_all(conn, FLAGS_SQL, {"mint": mint})


def snapshots(conn: sqlite3.Connection, mint: str) -> list[dict]:
    return _fetch_all(conn, LATEST_SNAPSHOTS_SQL, {"mint": mint})


def latest_runs(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute(LATEST_RUNS_SQL).fetchall()]


def last_success_runs(conn: sqlite3.Connection) -> list[dict]:
    """Newest `ok` run per job. `partial` is not a success for freshness."""
    return [dict(row) for row in conn.execute(LAST_SUCCESS_SQL).fetchall()]


def last_completed_runs(conn: sqlite3.Connection) -> list[dict]:
    """Newest run that finished its scope (`ok`) or most of it (`partial`).

    This is the clock for *staleness*: a partial run did reach the source and wrote rows, while a
    `failed` or `running` one did not. Whether that run left the stage healthy is a separate
    question, answered by its outcome.
    """
    return [dict(row) for row in conn.execute(LAST_COMPLETION_SQL).fetchall()]


def run_outcomes_since(conn: sqlite3.Connection, since: int) -> dict[str, dict[str, int]]:
    rows = conn.execute(RUN_OUTCOMES_SQL, {"since": int(since)}).fetchall()
    return {
        row["job"]: {"failed": int(row["failed"] or 0), "partial": int(row["partial"] or 0)}
        for row in rows
    }


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    row = conn.execute(COUNTS_SQL).fetchone()
    return {key: int(row[key]) for key in row.keys()}


def size_mb(conn: sqlite3.Connection) -> float:
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    return round(int(page_count) * int(page_size) / (1024 * 1024), 2)
