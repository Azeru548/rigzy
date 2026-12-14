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
SELECT job, run_id, started_at, finished_at, outcome, error
FROM (
  SELECT job, run_id, started_at, finished_at, outcome, error,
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

#: The newest observation of each rolling window for one pool. One feed body is one observation,
#: so all six windows share ``observed_ts``.
FLOW_LATEST_SQL = """
SELECT f.window, f.observed_ts, f.buys, f.sells, f.buyers, f.sellers, f.unique_traders,
       f.volume_usd, f.fdv_usd, f.market_cap_usd, f.base_price_usd, f.source, f.retrieved_at
FROM pool_flow_snapshot f
WHERE f.pool_address = :address
  AND f.observed_ts = (
        SELECT max(x.observed_ts) FROM pool_flow_snapshot x
        WHERE x.pool_address = f.pool_address
      )
ORDER BY f.observed_ts DESC, f.window
"""

FLOW_COVERAGE_SQL = """
SELECT count(*) AS rows,
       count(DISTINCT observed_ts) AS observations,
       min(observed_ts) AS first_observed_ts,
       max(observed_ts) AS last_observed_ts
FROM pool_flow_snapshot
WHERE pool_address = :address
"""

RESERVE_SERIES_SQL = """
SELECT observed_ts, reserve_usd, source, retrieved_at
FROM pool_reserve
WHERE pool_address = :address
ORDER BY observed_ts
"""

#: Cross-pool flow for one mint, bounded to the newest periods of each window.
#:
#: ``bucket_ts`` is a fixed period (integer division floors it), so feed bodies fetched seconds
#: apart land in the same period. ``ROW_NUMBER`` keeps one row per pool, window and period — the
#: newest — so a pool that two runs observed inside one period is counted once. ``DENSE_RANK``
#: then keeps only the newest ``:max_periods`` periods of each window.
CROSS_POOL_FLOW_SQL = """
WITH scoped AS (
  SELECT f.window AS window,
         f.pool_address AS pool_address,
         f.observed_ts AS observed_ts,
         (f.observed_ts / :bucket_seconds) * :bucket_seconds AS bucket_ts,
         f.buys AS buys,
         f.sells AS sells,
         f.volume_usd AS volume_usd,
         p.dex AS dex,
         p.relation AS relation
  FROM pool_flow_snapshot f
  JOIN pool p ON p.address = f.pool_address
  WHERE p.mint = :mint
),
deduped AS (
  SELECT scoped.*,
         ROW_NUMBER() OVER (
           PARTITION BY window, pool_address, bucket_ts ORDER BY observed_ts DESC
         ) AS row_rank
  FROM scoped
),
periods AS (
  SELECT DISTINCT window, bucket_ts FROM deduped WHERE row_rank = 1
),
ranked AS (
  SELECT window, bucket_ts,
         DENSE_RANK() OVER (PARTITION BY window ORDER BY bucket_ts DESC) AS period_rank
  FROM periods
)
SELECT d.window, d.pool_address, d.observed_ts, d.bucket_ts, d.buys, d.sells, d.volume_usd,
       d.dex, d.relation
FROM deduped d
JOIN ranked r ON r.window = d.window AND r.bucket_ts = d.bucket_ts
WHERE d.row_rank = 1 AND r.period_rank <= :max_periods
ORDER BY d.window, d.bucket_ts DESC, d.pool_address
"""

#: How many pools the mint has, and how many of them ever produced a flow observation.
CROSS_POOL_COVERAGE_SQL = """
SELECT
  (SELECT count(*) FROM pool WHERE mint = :mint) AS pools_total,
  (SELECT count(DISTINCT f.pool_address)
     FROM pool_flow_snapshot f
     JOIN pool p ON p.address = f.pool_address
    WHERE p.mint = :mint) AS pools_with_observations
"""

#: Every eligible token's row for the eight P4 metrics, whatever its status.
#:
#: Non-COMPUTED rows are kept on purpose: they are how the API counts the launches that could not
#: be ranked. Only tokens that pass the same eligibility gate as the cohort job are read.
OUTCOME_OBSERVATIONS_SQL = """
SELECT m.mint, m.metric, m.horizon, m.status, m.value,
       t.launch_day, p.dex, p.quote_class
FROM metric m
JOIN token t ON t.mint = m.mint
JOIN pool p ON p.address = t.canonical_pool AND p.relation = 'canonical'
WHERE t.state <> 'EXCLUDED'
  AND t.identity_confidence IN ('HIGH', 'MEDIUM')
  AND (
    (m.metric = 'price_change' AND m.horizon IN ('1h','6h','24h','7d'))
    OR (m.metric IN ('intraday_range','max_drawdown','volatility','time_to_peak')
        AND m.horizon = '')
  )
  -- The widest cohort rung is the launch month, so no other month can be a peer.
  AND (:launch_day IS NULL OR t.launch_day BETWEEN
        date(:launch_day, 'start of month')
        AND date(:launch_day, 'start of month', '+1 month', '-1 day'))
ORDER BY m.metric, m.horizon, m.mint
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


def latest_flow(conn: sqlite3.Connection, address: str) -> list[dict]:
    """Newest rolling-window rows for one pool (empty when collection has not started)."""
    return _fetch_all(conn, FLOW_LATEST_SQL, {"address": address})


def flow_coverage(conn: sqlite3.Connection, address: str) -> dict:
    """How much flow history exists: row count, distinct observations, first and last instant."""
    row = conn.execute(FLOW_COVERAGE_SQL, {"address": address}).fetchone()
    return {key: row[key] for key in row.keys()}


def reserve_series(conn: sqlite3.Connection, address: str) -> list[dict]:
    """Every retained reserve observation for one pool, oldest first."""
    return _fetch_all(conn, RESERVE_SERIES_SQL, {"address": address})


def cross_pool_flow(
    conn: sqlite3.Connection, mint: str, *, bucket_seconds: int, max_periods: int
) -> list[dict]:
    """Deduped flow rows of every pool of one mint, newest periods first."""
    return _fetch_all(
        conn,
        CROSS_POOL_FLOW_SQL,
        {"mint": mint, "bucket_seconds": int(bucket_seconds), "max_periods": int(max_periods)},
    )


def cross_pool_coverage(conn: sqlite3.Connection, mint: str) -> dict:
    """Total pools of the mint and how many ever produced a flow observation."""
    row = conn.execute(CROSS_POOL_COVERAGE_SQL, {"mint": mint}).fetchone()
    return {key: int(row[key] or 0) for key in row.keys()}


def outcome_observations(
    conn: sqlite3.Connection, launch_day: str | None = None
) -> list[dict]:
    """Eligible tokens' rows for the P4 metrics, with the cohort dimensions of each token.

    ``launch_day`` narrows the read to the subject's launch month, the widest rung of the P4
    ladder. Without it every eligible row is returned (used by tests and diagnostics).
    """
    return [
        dict(row)
        for row in conn.execute(OUTCOME_OBSERVATIONS_SQL, {"launch_day": launch_day}).fetchall()
    ]


def size_mb(conn: sqlite3.Connection) -> float:
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    return round(int(page_count) * int(page_size) / (1024 * 1024), 2)
