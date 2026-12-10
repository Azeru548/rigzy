"""M6 — historical cohort snapshots (spec §6, §7.5).

The job turns the metric rows M5 persisted into benchmarks that can be defended later:

* **Comparable only.** A subject is matched by launch day, DEX and quote-asset class, using the
  canonical pool. Initial liquidity is never a key: no historical reserve exists, so using the
  current snapshot would invent a comparison (§6.1).
* **Observed only.** Peers enter a distribution only when their own metric is ``COMPUTED``.
  ``GAP``, ``UNAVAILABLE`` and ``NOT_YET_ELAPSED`` peers are counted in ``excluded_by_status``.
  Nothing is imputed and nothing missing becomes a zero.
* **Widening is explicit.** The ladder is EXACT → drop DEX → drop quote class → week → month, and
  the level actually used is stored with the snapshot, so a caller cannot mistake a month-wide
  comparison for an exact-day one.
* **Small samples are refused.** Below 20 COMPUTED peers (20 for 7d too) the row says
  ``INSUFFICIENT_SAMPLE``/``ACCUMULATING`` and carries no percentile, no quartiles.
* **A snapshot is frozen.** Each row copies the benchmark it was ranked against. ``cohort_cell``
  is upserted in place, so without the copy an old snapshot would change meaning when new peers
  arrive.
* **Idempotent per hour.** ``snapshot_at`` is the UTC hour of the run: re-running the same clock
  rewrites the same rows with the same values. A later hour is a new generation, and older ones
  stay readable.

One transaction per subject: a failed write leaves no partial snapshot for that mint.

CLI::

    python -m backend.jobs.cohort_snapshot                    # every eligible token
    python -m backend.jobs.cohort_snapshot --mint <MINT>      # one mint (repeatable)
    python -m backend.jobs.cohort_snapshot --limit 20 --dry-run
    python -m backend.jobs.cohort_snapshot --as-of 2026-12-09T19:00:00Z
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from backend.config import db_path
from backend.db.migrate import init_db
from backend.engine.cohorts import (
    COHORT_HORIZONS,
    COMPUTED,
    Benchmark,
    CohortResult,
    Criteria,
    Observation,
    age_bucket,
    cell_members,
    cell_status,
    choose_rung,
    computed_values,
    evaluate,
    excluded_by_status,
    ladder,
)
from backend.engine.metrics import hour_floor
from backend.jobs.runlog import tx as _tx
from backend.sources.endpoints import InvalidIdentifier, validate_identifier

LOGGER = logging.getLogger("rigzy.cohort")

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 3

_OUTCOME_EXIT = {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_FAILED}

#: Cohort membership is a pricing comparison, so only price change has cells (§6.1).
METRIC = "price_change"

WORK_SQL = f"""
SELECT t.mint, t.launch_ts, t.launch_day, t.identity_confidence, p.dex, p.quote_class
FROM token t
JOIN pool p ON p.address = t.canonical_pool AND p.relation = 'canonical'
WHERE t.state <> 'EXCLUDED'
  AND t.identity_confidence IN ('HIGH', 'MEDIUM')
  AND EXISTS (
        SELECT 1 FROM metric m
        WHERE m.mint = t.mint AND m.metric = '{METRIC}' AND m.status = 'COMPUTED'
      )
ORDER BY t.launch_ts DESC, t.mint ASC
"""

OBSERVATION_SQL = f"""
SELECT m.mint, m.status, m.value, t.launch_day, p.dex, p.quote_class
FROM metric m
JOIN token t ON t.mint = m.mint
JOIN pool p ON p.address = t.canonical_pool AND p.relation = 'canonical'
WHERE m.metric = '{METRIC}' AND m.horizon = ?
  AND t.state <> 'EXCLUDED'
  AND t.identity_confidence IN ('HIGH', 'MEDIUM')
ORDER BY m.mint
"""

SUBJECT_SQL = """
SELECT t.mint, t.launch_ts, t.launch_day, t.state, t.identity_confidence, t.canonical_pool,
       p.dex, p.quote_class, p.relation
FROM token t
LEFT JOIN pool p ON p.address = t.canonical_pool
WHERE t.mint = ?
"""

CELL_SQL = """
INSERT INTO cohort_cell (
  cell_key, horizon, launch_day, dex, quote_class, level, window_start, window_end,
  n_peers, n_computed, status, p25, p50, p75, p90, min_value, max_value,
  excluded_by_status, computed_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(cell_key) DO UPDATE SET
  horizon = excluded.horizon, launch_day = excluded.launch_day, dex = excluded.dex,
  quote_class = excluded.quote_class, level = excluded.level,
  window_start = excluded.window_start, window_end = excluded.window_end,
  n_peers = excluded.n_peers, n_computed = excluded.n_computed, status = excluded.status,
  p25 = excluded.p25, p50 = excluded.p50, p75 = excluded.p75, p90 = excluded.p90,
  min_value = excluded.min_value, max_value = excluded.max_value,
  excluded_by_status = excluded.excluded_by_status, computed_at = excluded.computed_at
"""

SNAPSHOT_SQL = """
INSERT INTO cohort_snapshot (
  mint, horizon, snapshot_at, cell_key, level, window_start, window_end, age_bucket,
  n_peers, n_computed, peers_required, status, value, percentile, rank_less, rank_equal,
  p25, p50, p75, p90, min_value, max_value, excluded_by_status, run_id, computed_at)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(mint, horizon, snapshot_at) DO UPDATE SET
  cell_key = excluded.cell_key, level = excluded.level,
  window_start = excluded.window_start, window_end = excluded.window_end,
  age_bucket = excluded.age_bucket, n_peers = excluded.n_peers,
  n_computed = excluded.n_computed, peers_required = excluded.peers_required,
  status = excluded.status, value = excluded.value, percentile = excluded.percentile,
  rank_less = excluded.rank_less, rank_equal = excluded.rank_equal,
  p25 = excluded.p25, p50 = excluded.p50, p75 = excluded.p75, p90 = excluded.p90,
  min_value = excluded.min_value, max_value = excluded.max_value,
  excluded_by_status = excluded.excluded_by_status, run_id = excluded.run_id,
  computed_at = excluded.computed_at
"""


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty_delta() -> dict:
    """Per-subject counter block, merged only when its transaction committed."""
    return {
        "snapshots_written": 0,
        "snapshots_computed": 0,
        "snapshots_insufficient": 0,
        "snapshots_accumulating": 0,
        "horizons_evaluated": 0,
        "metric_rows_missing": 0,
        "cohort_sizes": {},
        "levels": {},
        "statuses": {},
        "subject_statuses": {},
    }


def _merge_counts(target: dict, delta: dict) -> None:
    """Recursively add counts (``statuses`` and ``subject_statuses`` are nested by horizon)."""
    for key, value in delta.items():
        if isinstance(value, dict):
            _merge_counts(target.setdefault(key, {}), value)
        else:
            target[key] = target.get(key, 0) + value


def _merge_delta(counters: dict, delta: dict) -> None:
    _merge_counts(counters, delta)


def _parse_iso(value: str) -> int:
    """Parse an ISO-8601 instant as UTC epoch seconds (a missing zone means UTC)."""
    text = value.strip().replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"not an ISO-8601 instant: {value!r}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


# --------------------------------------------------------------------------- #
# options and results
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CohortOptions:
    """What to snapshot this run."""

    mints: tuple[str, ...] | None = None
    limit: int = 0
    dry_run: bool = False
    as_of: int | None = None
    horizons: tuple[str, ...] = COHORT_HORIZONS

    def __post_init__(self) -> None:
        if self.limit < 0:
            raise ValueError("limit must be >= 0 (0 means no bound)")
        for horizon in self.horizons:
            if horizon not in COHORT_HORIZONS:
                raise ValueError(f"unknown horizon {horizon!r}; expected {COHORT_HORIZONS}")
        for mint in self.mints or ():
            validate_identifier(mint, "mint")


@dataclass
class HorizonOutcome:
    """One subject's cohort result at one horizon."""

    horizon: str
    subject_status: str
    cohort_status: str | None = None
    level: str | None = None
    cell_key: str | None = None
    n_peers: int | None = None
    n_computed: int | None = None
    percentile: float | None = None

    def as_report_row(self) -> dict:
        return {
            "horizon": self.horizon,
            "subject_status": self.subject_status,
            "cohort_status": self.cohort_status,
            "level": self.level,
            "cell_key": self.cell_key,
            "n_peers": self.n_peers,
            "n_computed": self.n_computed,
            "percentile": self.percentile,
        }


@dataclass
class TokenResult:
    """What happened to one subject token this run."""

    mint: str
    status: str  # snapshotted | skipped | not_found | failed
    detail: str | None = None
    horizons: list[HorizonOutcome] = field(default_factory=list)

    def as_report_row(self) -> dict:
        return {
            "mint": self.mint,
            "status": self.status,
            "detail": self.detail,
            "horizons": {row.horizon: row.as_report_row() for row in self.horizons},
        }


@dataclass
class CohortRunResult:
    run_id: str
    outcome: str
    snapshot_at: int
    as_of: int
    started_at: int
    finished_at: int
    dry_run: bool
    counters: dict = field(default_factory=dict)
    tokens: list[TokenResult] = field(default_factory=list)
    error: str | None = None

    @property
    def exit_code(self) -> int:
        return _OUTCOME_EXIT[self.outcome]

    @property
    def summary(self) -> str:
        c = self.counters
        statuses = c.get("statuses", {})
        status_bits = "; ".join(
            f"{horizon} " + ", ".join(f"{s} {n}" for s, n in sorted(counts.items()))
            for horizon, counts in sorted(statuses.items())
            if counts
        )
        sizes = c.get("cohort_sizes", {})
        size_bits = ", ".join(f"n={size}: {count}" for size, count in sorted(
            sizes.items(), key=lambda item: int(item[0])))
        levels = c.get("levels", {})
        level_bits = ", ".join(f"{level} {count}" for level, count in sorted(levels.items()))
        lines = [
            f"cohort {self.run_id}: outcome={self.outcome}"
            + (" (dry-run)" if self.dry_run else ""),
            f"  snapshot at    {_iso(self.snapshot_at)}",
            f"  tokens         {c.get('tokens_processed', 0)} processed,"
            f" {c.get('tokens_skipped', 0)} skipped,"
            f" {c.get('tokens_failed', 0)} failed of"
            f" {c.get('tokens_considered', 0)} considered",
            f"  snapshots      {c.get('snapshots_written', 0)} written"
            f" ({c.get('snapshots_computed', 0)} computed,"
            f" {c.get('snapshots_insufficient', 0)} insufficient,"
            f" {c.get('snapshots_accumulating', 0)} accumulating)",
            f"  cells          {c.get('cells_written', 0)} written"
            f" ({c.get('cells_computed', 0)} computed)",
            f"  cohort sizes   {size_bits or '-'}",
            f"  levels         {level_bits or '-'}",
            f"  cohort status  {status_bits or '-'}",
            f"  duration       {self.finished_at - self.started_at}s",
        ]
        if self.error:
            lines.append(f"  error          {self.error}")
        return "\n".join(lines)

    def to_report(self) -> dict:
        """Sanitized run report: counts and cell definitions, never a symbol or a secret."""
        return {
            "job": "cohort_snapshot",
            "run_id": self.run_id,
            "outcome": self.outcome,
            "dry_run": self.dry_run,
            "as_of": _iso(self.as_of),
            "snapshot_at": _iso(self.snapshot_at),
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "counters": self.counters,
            "error": self.error,
            "tokens": [t.as_report_row() for t in self.tokens[:25]],
        }


def make_run_id(as_of: int, options: CohortOptions) -> str:
    """``cohort_snapshot-<window>-<hash8>``; deterministic per UTC hour and option set."""
    window = hour_floor(as_of)
    stamp = datetime.fromtimestamp(window, timezone.utc).strftime("%Y%m%dT%H%MZ")
    key = ",".join(options.mints) if options.mints else f"all|{options.limit}"
    horizons = ",".join(options.horizons)
    digest = hashlib.sha256(f"{key}|{horizons}".encode("utf-8")).hexdigest()[:8]
    return f"cohort_snapshot-{stamp}-{digest}"


# --------------------------------------------------------------------------- #
# work list and observations
# --------------------------------------------------------------------------- #
def select_work(conn: sqlite3.Connection, options: CohortOptions) -> list[str]:
    """Subject mints: explicit ones, or every eligible token, bounded by ``limit``."""
    if options.mints is not None:
        return list(dict.fromkeys(options.mints))
    mints = [row["mint"] for row in conn.execute(WORK_SQL).fetchall()]
    if options.limit:
        mints = mints[: options.limit]
    return mints


def load_observations(conn: sqlite3.Connection, horizon: str) -> list[Observation]:
    """Every eligible token's metric row at ``horizon``, whatever its status.

    Non-``COMPUTED`` rows stay in the list on purpose: they are how ``excluded_by_status`` and
    ``n_peers`` count the launches that exist but cannot be ranked (§3.2).
    """
    rows = conn.execute(OBSERVATION_SQL, (horizon,)).fetchall()
    return [
        Observation(
            mint=row["mint"],
            launch_day=row["launch_day"],
            dex=row["dex"],
            quote_class=row["quote_class"],
            status=row["status"],
            value=row["value"],
        )
        for row in rows
    ]


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def _write_cell(
    conn: sqlite3.Connection,
    criteria: Criteria,
    members: list[Observation],
    *,
    computed_at: int,
) -> str:
    """Upsert the cell distribution and return the status it was given."""
    values = computed_values(members)
    status = cell_status(len(values), horizon=criteria.horizon)
    benchmark = Benchmark.from_values(values) if status == COMPUTED else None
    conn.execute(
        CELL_SQL,
        (
            criteria.cell_key,
            criteria.horizon,
            criteria.launch_day,
            criteria.dex,
            criteria.quote_class,
            criteria.level,
            criteria.window_start,
            criteria.window_end,
            len(members),
            len(values),
            status,
            benchmark.p25 if benchmark else None,
            benchmark.p50 if benchmark else None,
            benchmark.p75 if benchmark else None,
            benchmark.p90 if benchmark else None,
            benchmark.min_value if benchmark else None,
            benchmark.max_value if benchmark else None,
            json.dumps(excluded_by_status(members), sort_keys=True),
            computed_at,
        ),
    )
    return status


def _write_snapshot(
    conn: sqlite3.Connection,
    *,
    subject: dict,
    criteria: Criteria,
    result: CohortResult,
    value: float,
    run_id: str,
    snapshot_at: int,
    computed_at: int,
) -> None:
    """Write one frozen comparison (idempotent on ``(mint, horizon, snapshot_at)``)."""
    benchmark = result.benchmark
    conn.execute(
        SNAPSHOT_SQL,
        (
            subject["mint"],
            criteria.horizon,
            snapshot_at,
            criteria.cell_key,
            criteria.level,
            criteria.window_start,
            criteria.window_end,
            age_bucket(max(0, computed_at - int(subject["launch_ts"]))),
            result.n_peers,
            result.n_computed,
            result.peers_required,
            result.status,
            value,
            result.percentile,
            result.rank_less,
            result.rank_equal,
            benchmark.p25 if benchmark else None,
            benchmark.p50 if benchmark else None,
            benchmark.p75 if benchmark else None,
            benchmark.p90 if benchmark else None,
            benchmark.min_value if benchmark else None,
            benchmark.max_value if benchmark else None,
            json.dumps(result.excluded_by_status, sort_keys=True),
            run_id,
            computed_at,
        ),
    )


# --------------------------------------------------------------------------- #
# one subject
# --------------------------------------------------------------------------- #
def _eligibility_problem(row: sqlite3.Row | None) -> str | None:
    """Why a token cannot be a subject, or ``None`` when it can."""
    if row is None:
        return "mint is not in the database"
    if row["state"] == "EXCLUDED":
        return "state=EXCLUDED"
    if row["identity_confidence"] not in ("HIGH", "MEDIUM"):
        return f"identity_confidence={row['identity_confidence']} (LOW is not scored)"
    if not row["canonical_pool"] or row["dex"] is None:
        return "no canonical pool"
    if row["relation"] != "canonical":
        return f"canonical pool relation={row['relation']}"
    return None


def _snapshot_subject(
    conn: sqlite3.Connection,
    subject: dict,
    *,
    observations: dict[str, list[Observation]],
    options: CohortOptions,
    run_id: str,
    snapshot_at: int,
    computed_at: int,
    counters: dict,
) -> tuple[list[HorizonOutcome], list[tuple[str, str]]]:
    """Evaluate every horizon for one subject, persisting inside the caller's transaction.

    Returns the per-horizon outcomes and the ``(cell_key, status)`` pairs actually written. Cell
    counters are merged by the caller so a rolled-back subject counts nothing and a shared cell
    is counted once per run.
    """
    outcomes: list[HorizonOutcome] = []
    cell_notes: list[tuple[str, str]] = []

    for horizon in options.horizons:
        counters["horizons_evaluated"] += 1
        row = conn.execute(
            "SELECT status, value FROM metric WHERE mint = ? AND metric = ? AND horizon = ?",
            (subject["mint"], METRIC, horizon),
        ).fetchone()
        status = "MISSING" if row is None else row["status"]
        counters["subject_statuses"].setdefault(horizon, {})
        counters["subject_statuses"][horizon][status] = (
            counters["subject_statuses"][horizon].get(status, 0) + 1
        )
        outcome = HorizonOutcome(horizon=horizon, subject_status=status)
        outcomes.append(outcome)

        if row is None or status != COMPUTED or row["value"] is None:
            # Missing, immature and failed observations keep their own state; they are never
            # ranked and never become a zero.
            if status == "MISSING":
                counters["metric_rows_missing"] += 1
            continue

        value = float(row["value"])
        rungs = ladder(horizon, subject["launch_day"], subject["dex"], subject["quote_class"])
        criteria, peer_rows = choose_rung(
            rungs, observations[horizon], subject_mint=subject["mint"]
        )
        result = evaluate(value, peer_rows, horizon=horizon)

        outcome.cohort_status = result.status
        outcome.level = criteria.level
        outcome.cell_key = criteria.cell_key
        outcome.n_peers = result.n_peers
        outcome.n_computed = result.n_computed
        outcome.percentile = result.percentile

        counters["statuses"].setdefault(horizon, {})
        counters["statuses"][horizon][result.status] = (
            counters["statuses"][horizon].get(result.status, 0) + 1
        )
        counters["levels"][criteria.level] = counters["levels"].get(criteria.level, 0) + 1
        size = str(result.n_computed)
        counters["cohort_sizes"][size] = counters["cohort_sizes"].get(size, 0) + 1
        if result.status == COMPUTED:
            counters["snapshots_computed"] += 1
        elif result.status == "ACCUMULATING":
            counters["snapshots_accumulating"] += 1
        else:
            counters["snapshots_insufficient"] += 1

        if options.dry_run:
            continue

        members = cell_members(criteria, observations[horizon])
        cell_notes.append(
            (criteria.cell_key, _write_cell(conn, criteria, members, computed_at=computed_at))
        )
        _write_snapshot(
            conn,
            subject=subject,
            criteria=criteria,
            result=result,
            value=value,
            run_id=run_id,
            snapshot_at=snapshot_at,
            computed_at=computed_at,
        )
        counters["snapshots_written"] += 1

    return outcomes, cell_notes


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def run_cohorts(
    conn: sqlite3.Connection,
    options: CohortOptions | None = None,
    *,
    now: int | None = None,
    run_id: str | None = None,
) -> CohortRunResult:
    """Build one snapshot generation. Restart-safe: every input comes from the database."""
    options = options or CohortOptions()
    as_of = int(now if now is not None else (options.as_of or time.time()))
    snapshot_at = hour_floor(as_of)
    run_id = run_id or make_run_id(as_of, options)

    counters: dict = {
        "tokens_considered": 0,
        "tokens_processed": 0,
        "tokens_skipped": 0,
        "tokens_failed": 0,
        "snapshots_written": 0,
        "snapshots_computed": 0,
        "snapshots_insufficient": 0,
        "snapshots_accumulating": 0,
        "cells_written": 0,
        "cells_computed": 0,
        "horizons_evaluated": 0,
        "metric_rows_missing": 0,
        "cohort_sizes": {},
        "levels": {},
        "statuses": {},
        "subject_statuses": {},
        "failures": [],
        "dry_run": options.dry_run,
    }
    result = CohortRunResult(
        run_id=run_id,
        outcome="failed",
        snapshot_at=snapshot_at,
        as_of=as_of,
        started_at=as_of,
        finished_at=as_of,
        dry_run=options.dry_run,
        counters=counters,
    )

    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome, counters)"
        " VALUES (?, 'cohort_snapshot', ?, 'running', '{}')"
        " ON CONFLICT(run_id) DO UPDATE SET started_at = excluded.started_at,"
        " finished_at = NULL, outcome = 'running', counters = '{}', error = NULL",
        (run_id, as_of),
    )

    mints = select_work(conn, options)
    counters["tokens_considered"] = len(mints)

    observations: dict[str, list[Observation]] = {
        horizon: load_observations(conn, horizon) for horizon in options.horizons
    }
    written_cells: set[str] = set()

    for mint in mints:
        row = conn.execute(SUBJECT_SQL, (mint,)).fetchone()
        problem = _eligibility_problem(row)
        if problem is not None:
            result.tokens.append(TokenResult(mint=mint, status="skipped", detail=problem))
            counters["tokens_skipped"] += 1
            continue

        subject = {
            "mint": row["mint"],
            "launch_ts": int(row["launch_ts"]),
            "launch_day": row["launch_day"],
            "dex": row["dex"],
            "quote_class": row["quote_class"],
        }
        # Counters are collected in a delta and merged only after the commit, so a rolled-back
        # subject contributes nothing to the reported totals.
        delta = _empty_delta()
        try:
            with _tx(conn):
                outcomes, cell_notes = _snapshot_subject(
                    conn,
                    subject,
                    observations=observations,
                    options=options,
                    run_id=run_id,
                    snapshot_at=snapshot_at,
                    computed_at=as_of,
                    counters=delta,
                )
        except sqlite3.Error as exc:
            counters["tokens_failed"] += 1
            if len(counters["failures"]) < 20:
                counters["failures"].append({"mint": mint, "error": str(exc)})
            result.tokens.append(
                TokenResult(mint=mint, status="failed", detail=f"write_failed: {exc}")
            )
            _log("subject_failed", mint=mint, error=str(exc))
            continue

        _merge_delta(counters, delta)
        for key, cell_written_status in cell_notes:
            if key in written_cells:
                continue
            written_cells.add(key)
            counters["cells_written"] += 1
            if cell_written_status == COMPUTED:
                counters["cells_computed"] += 1
        result.tokens.append(TokenResult(mint=mint, status="snapshotted", horizons=outcomes))
        counters["tokens_processed"] += 1
        _log("subject_snapshotted", mint=mint, horizons=len(outcomes))

    finished = int(time.time()) if now is None else as_of
    result.finished_at = max(finished, as_of)

    if counters["tokens_failed"] and counters["tokens_processed"] == 0:
        outcome = "failed"
    elif counters["tokens_failed"] or counters["tokens_skipped"]:
        # A skipped token is only a problem when it was asked for by name.
        outcome = "partial" if (counters["tokens_failed"] or options.mints) else "ok"
    else:
        outcome = "ok"
    result.outcome = outcome
    if counters["failures"]:
        result.error = counters["failures"][0]["error"]

    conn.execute(
        "UPDATE ingest_run SET finished_at = ?, outcome = ?, counters = ?, error = ?"
        " WHERE run_id = ?",
        (result.finished_at, outcome, json.dumps(counters, sort_keys=True), result.error, run_id),
    )
    _log(
        "run_finished",
        run_id=run_id,
        outcome=outcome,
        processed=counters["tokens_processed"],
        snapshots=counters["snapshots_written"],
        dry_run=options.dry_run,
    )
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.cohort_snapshot",
        description="Rigzy M6 — build historical cohort snapshots from persisted metrics.",
        epilog=(
            "exit codes: 0 every eligible token snapshotted, 3 partial (a write failed or a "
            "named mint is not eligible), 1 failed (nothing snapshotted or a database error)"
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument(
        "--mint",
        action="append",
        default=None,
        metavar="MINT",
        help="snapshot only this mint (repeatable); default is every eligible token",
    )
    parser.add_argument(
        "--limit", type=int, default=0, metavar="N", help="snapshot at most N tokens (0 = no bound)"
    )
    parser.add_argument(
        "--as-of",
        default=None,
        metavar="ISO8601",
        help="clock for this generation (default: now); the snapshot hour is floored from it",
    )
    parser.add_argument(
        "--horizon",
        action="append",
        default=None,
        choices=COHORT_HORIZONS,
        help="restrict to this horizon (repeatable); default is all four",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="evaluate cohorts without writing cells or snapshots"
    )
    parser.add_argument("--report", default=None, help="write a sanitized JSON run report here")
    parser.add_argument("--run-id", default=None, help="override the deterministic run id")
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )

    try:
        as_of = _parse_iso(args.as_of) if args.as_of else None
        options = CohortOptions(
            mints=tuple(args.mint) if args.mint else None,
            limit=args.limit,
            dry_run=args.dry_run,
            as_of=as_of,
            horizons=tuple(args.horizon) if args.horizon else COHORT_HORIZONS,
        )
    except (ValueError, InvalidIdentifier) as exc:
        print(f"cohort_snapshot: {exc}", file=sys.stderr)
        return EXIT_FAILED

    path = Path(args.db) if args.db else db_path()
    conn = None
    try:
        conn = init_db(path)
        result = run_cohorts(conn, options, now=as_of, run_id=args.run_id)
    except sqlite3.Error as exc:
        print(f"cohort_snapshot: database error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        if conn is not None:
            conn.close()

    print(result.summary)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(result.to_report(), indent=2) + "\n", encoding="utf-8"
        )
        print(f"report written to {report_path}")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
