"""Offline recomputation of derived metrics from stored candles.

Why this exists: derived metrics can be rebuilt from ``candle`` rows alone, and the data model
says so (derived data is recomputable). This job is the controlled way to do it after a formula
fix or a source change, **without a network request and without spending a credit**.

Safety rules this module keeps:

* It never constructs a client, never reads an API key and never imports the transport.
* It writes only ``metric`` and ``metric_component`` rows for the metrics it is asked to
  recompute. It never inserts, updates or deletes a candle, a token, a pool or a snapshot.
* It writes no ``ingest_run`` row: a recomputed value carries an **unchanged**
  ``retrieved_at``/``run_id`` from the observation that fetched the candles.
* One transaction per token: a failure rolls that token back and leaves the others untouched.
* Bounded: ``--mint`` for one token, ``--limit`` for at most N tokens, ``--batch-size`` to run
  the selection in small batches. ``--dry-run`` computes and reports without writing anything.
* A token whose canonical pool changed after its last observation, and whose current pool has
  no stored hourly candles, is blocked and skipped. Its old-pool metrics are never overwritten
  until current-pool candles exist.
* Price change (``--include-price-change``) uses the same source selection as ``observe``:
  the token/pool mismatch rule picks the primary series, and a ``GAP`` on the primary falls
  back to the other series only when that series computes a value.

CLI::

    python -m backend.jobs.recompute --db var/soak/m8_soak.db --dry-run
    python -m backend.jobs.recompute --mint <MINT> --include-price-change --dry-run
    python -m backend.jobs.recompute --limit 25 --batch-size 5 --include-price-change
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from backend.config import db_path
from backend.db.migrate import init_db
from backend.engine.metrics import (
    COMPUTED,
    GAP,
    HOUR,
    PRICE_HORIZONS,
    MetricResult,
    ObservedCandle,
    intraday_range,
    max_drawdown,
    pool_price_source,
    price_change,
    series_mismatch,
    time_to_peak,
    volatility,
)
from backend.jobs.observe import _load_candles, _upsert_metric
from backend.jobs.runlog import tx
from backend.sources.endpoints import InvalidIdentifier, validate_identifier

#: The P1 metric names this job may write. Nothing else is touched.
P1_METRICS: tuple[str, ...] = (
    "intraday_range",
    "volatility",
    "max_drawdown",
    "time_to_peak",
)

#: ``(name, function)`` in a fixed order, so a run report is stable.
FUNCTIONS: tuple[tuple[str, Callable[..., MetricResult]], ...] = (
    ("intraday_range", intraday_range),
    ("volatility", volatility),
    ("max_drawdown", max_drawdown),
    ("time_to_peak", time_to_peak),
)

EXIT_OK = 0
EXIT_NOTHING = 2
EXIT_FAILED = 1


@dataclass(frozen=True)
class RecomputeOptions:
    mints: tuple[str, ...] | None = None
    limit: int = 0
    dry_run: bool = False
    include_price_change: bool = False
    batch_size: int = 0
    exclude_metrics: tuple[str, ...] = ()
    only_metrics: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.limit < 0:
            raise ValueError("limit must be >= 0 (0 means no bound)")
        if self.batch_size < 0:
            raise ValueError("batch_size must be >= 0 (0 means one batch)")
        for name in self.exclude_metrics:
            if name not in P1_METRICS and name != "price_change":
                raise ValueError(f"unknown metric to exclude: {name!r}")
        if self.only_metrics is not None:
            for name in self.only_metrics:
                if name not in P1_METRICS and name != "price_change":
                    raise ValueError(f"unknown metric to include: {name!r}")
        for mint in self.mints or ():
            validate_identifier(mint, "mint")


@dataclass
class TokenReport:
    mint: str
    status: str  # recomputed | dry_run | skipped | blocked | failed
    detail: str | None = None
    metrics: dict[str, str] = field(default_factory=dict)
    changes: list[dict] = field(default_factory=list)


@dataclass
class RecomputeResult:
    dry_run: bool
    computed_at: int
    tokens: list[TokenReport] = field(default_factory=list)
    rows_written: int = 0
    statuses: dict[str, dict[str, int]] = field(default_factory=dict)
    batches_processed: int = 0

    @property
    def summary(self) -> str:
        bits = ", ".join(
            f"{name} " + ", ".join(f"{status} {count}" for status, count in sorted(counts.items()))
            for name, counts in sorted(self.statuses.items())
        )
        return "\n".join(
            [
                f"recompute (offline, no API call): {len(self.tokens)} tokens,"
                f" {self.rows_written} metric rows written"
                + (f" in {self.batches_processed} batch(es)" if self.batches_processed else "")
                + (" (dry-run)" if self.dry_run else ""),
                f"  statuses  {bits or '-'}",
            ]
        )


WORK_SQL = """
SELECT mint, launch_ts, canonical_pool, updated_at, last_observed_at
FROM token
WHERE state IN ('RESOLVED', 'OBSERVING', 'FROZEN')
ORDER BY launch_ts DESC, mint ASC
"""


def _select(conn: sqlite3.Connection, options: RecomputeOptions) -> list[sqlite3.Row]:
    if options.mints is not None:
        wanted = list(dict.fromkeys(options.mints))
        rows = conn.execute(
            f"SELECT mint, launch_ts, canonical_pool, updated_at, last_observed_at"
            f" FROM token WHERE mint IN ({','.join('?' * len(wanted))}) ORDER BY launch_ts DESC",
            wanted,
        ).fetchall()
        return rows
    rows = conn.execute(WORK_SQL).fetchall()
    return rows[: options.limit] if options.limit else rows


def _stored_provenance(
    conn: sqlite3.Connection, mint: str, metric: str, horizon: str
) -> tuple[int | None, str | None]:
    """The retrieval time and run already recorded for a row, so they are never overwritten."""
    row = conn.execute(
        "SELECT retrieved_at, run_id FROM metric WHERE mint = ? AND metric = ? AND horizon = ?",
        (mint, metric, horizon),
    ).fetchone()
    if row is None:
        return None, None
    return row["retrieved_at"], row["run_id"]


def _old_row(conn: sqlite3.Connection, mint: str, metric: str, horizon: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT status, value, series_scope, bucket_ts, computed_at, retrieved_at, run_id"
        " FROM metric WHERE mint = ? AND metric = ? AND horizon = ?",
        (mint, metric, horizon),
    ).fetchone()


def _plan_token(
    conn: sqlite3.Connection, row: sqlite3.Row, *, computed_at: int, include_price_change: bool,
    options: RecomputeOptions | None = None,
) -> tuple[list[tuple[str, str, MetricResult, str]], str | None, str | None]:
    """Compute the proposed rows for one token from stored candles only.

    Returns ``(planned, skip_detail, blocked_detail)``. ``planned`` items are
    ``(metric, horizon, result, series_scope)`` using exactly the ``observe`` source rules:
    mismatch decides the primary series; a ``GAP`` falls back to the other series only when
    that series computes a value.
    """
    options = options or RecomputeOptions(include_price_change=include_price_change)
    mint = row["mint"]
    launch_ts = int(row["launch_ts"])
    pool = row["canonical_pool"]
    start = launch_ts - (launch_ts % HOUR)

    only = options.only_metrics

    def _wanted(name: str) -> bool:
        if only is not None and name not in only:
            return False
        return name not in options.exclude_metrics

    token_hour: list[ObservedCandle] = _load_candles(
        conn, "token", mint, "hour", start_ts=start, end_ts=computed_at
    )
    pool_hour: list[ObservedCandle] = []
    if pool:
        pool_hour = _load_candles(conn, "pool", pool, "hour", start_ts=start, end_ts=computed_at)

    if not token_hour and not pool_hour:
        return [], "no stored hourly candles", None

    # Canonical-pool change guard: the stored metrics may describe the old pool. Until the
    # current pool has candles, do not overwrite them with a recomputation that cannot see it.
    updated_at = row["updated_at"]
    last_observed_at = row["last_observed_at"]
    if (
        pool
        and last_observed_at is not None
        and updated_at is not None
        and int(updated_at) > int(last_observed_at)
        and not pool_hour
    ):
        return (
            [],
            None,
            "canonical pool changed after last observation and has no stored candles;"
            " old-pool metrics left untouched",
        )

    exceeded, _delta, _bucket, compared, token_buckets = series_mismatch(
        token_hour, pool_hour, launch_ts=launch_ts, now=computed_at
    )
    use_pool = pool_price_source(
        exceeded=exceeded, compared=compared, token_buckets=token_buckets
    )
    if use_pool and pool_hour:
        primary, primary_scope = pool_hour, "pool"
        fallback, fallback_scope = token_hour, "token"
    else:
        primary, primary_scope = token_hour, "token"
        fallback, fallback_scope = pool_hour, "pool"

    def evaluate(function: Callable[..., MetricResult], **kwargs: object) -> tuple[MetricResult, str]:
        result = function(primary, launch_ts=launch_ts, now=computed_at, available=True, **kwargs)
        if result.status != GAP:
            return result, primary_scope
        alternative = function(
            fallback, launch_ts=launch_ts, now=computed_at, available=True, **kwargs
        )
        if alternative.status == COMPUTED:
            return alternative, fallback_scope
        return result, primary_scope

    planned: list[tuple[str, str, MetricResult, str]] = []
    if include_price_change and _wanted("price_change"):
        for label, seconds in PRICE_HORIZONS:
            result, scope = evaluate(price_change, horizon=seconds)
            planned.append(("price_change", label, result, scope))
    for name, function in FUNCTIONS:
        if not _wanted(name):
            continue
        result, scope = evaluate(function)
        planned.append((name, "", result, scope))
    return planned, None, None


def _changes(conn: sqlite3.Connection, mint: str, planned, launch_ts: int) -> list[dict]:
    changes: list[dict] = []
    launch_bucket = launch_ts - (launch_ts % HOUR)
    for metric, horizon, result, scope in planned:
        old = _old_row(conn, mint, metric, horizon)
        if old is None:
            status_changed = True
        else:
            status_changed = (
                old["status"] != result.status
                or old["value"] != result.value
                or old["series_scope"] != scope
            )
        entry_ts = None
        for comp in result.components:
            if comp.name == "entry":
                entry_ts = comp.bucket_ts
        changes.append(
            {
                "metric": metric,
                "horizon": horizon,
                "old_status": old["status"] if old else None,
                "old_value": old["value"] if old else None,
                "old_series_scope": old["series_scope"] if old else None,
                "new_status": result.status,
                "new_value": result.value,
                "new_series_scope": scope,
                "bucket_ts": result.bucket_ts,
                "launch_bucket_ts": launch_bucket,
                "entry_bucket_ts": entry_ts,
                "entry_value": result.component("entry"),
                "status_changed": status_changed,
                "note": result.note,
            }
        )
    return changes


def recompute(
    conn: sqlite3.Connection,
    options: RecomputeOptions | None = None,
    *,
    now: int | None = None,
) -> RecomputeResult:
    """Recompute the selected metrics for the selected tokens. No network, ever."""
    options = options or RecomputeOptions()
    computed_at = int(now if now is not None else time.time())
    result = RecomputeResult(dry_run=options.dry_run, computed_at=computed_at)

    selected = _select(conn, options)
    if options.batch_size:
        batches = [selected[i : i + options.batch_size] for i in range(0, len(selected), options.batch_size)]
    else:
        batches = [selected] if selected else []
    result.batches_processed = len(batches)

    for batch in batches:
        for row in batch:
            mint = row["mint"]
            planned, skip_detail, blocked_detail = _plan_token(
                conn, row, computed_at=computed_at,
                include_price_change=options.include_price_change, options=options,
            )
            if skip_detail:
                result.tokens.append(TokenReport(mint=mint, status="skipped", detail=skip_detail))
                continue
            if blocked_detail:
                result.tokens.append(TokenReport(mint=mint, status="blocked", detail=blocked_detail))
                continue

            report = TokenReport(
                mint=mint,
                status="dry_run" if options.dry_run else "recomputed",
                changes=_changes(conn, mint, planned, int(row["launch_ts"])),
            )
            for metric, horizon, metric_result, _scope in planned:
                key = f"{metric}:{horizon}" if horizon else metric
                report.metrics[key] = metric_result.status
                result.statuses.setdefault(key, {})
                result.statuses[key][metric_result.status] = (
                    result.statuses[key].get(metric_result.status, 0) + 1
                )

            if not options.dry_run:
                try:
                    with tx(conn):
                        for metric, horizon, metric_result, scope in planned:
                            retrieved_at, run_id = _stored_provenance(conn, mint, metric, horizon)
                            written = _upsert_metric(
                                conn, mint, metric, horizon, metric_result,
                                series_scope=scope, retrieved_at=retrieved_at,
                                now=computed_at, run_id=run_id,
                            )
                            result.rows_written += int(written)
                except Exception as exc:  # per-token rollback: tx() already rolled back
                    report.status = "failed"
                    report.detail = f"write_failed: {exc}"
                    result.tokens.append(report)
                    continue
            result.tokens.append(report)

    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.recompute",
        description="Recompute derived metrics from stored candles. Offline: no request, no credit.",
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH)")
    parser.add_argument("--mint", action="append", default=None, metavar="MINT", help="recompute only this mint")
    parser.add_argument("--limit", type=int, default=0, metavar="N", help="at most N tokens")
    parser.add_argument("--batch-size", type=int, default=0, metavar="N", help="tokens per batch (0 = one batch)")
    parser.add_argument("--include-price-change", action="store_true", help="also recompute price_change at 1h/6h/24h/7d")
    parser.add_argument("--exclude-metric", action="append", default=None, metavar="NAME", help="never write this metric (repeatable)")
    parser.add_argument("--only-metric", action="append", default=None, metavar="NAME", help="write only these metrics (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="compute and report, write nothing")
    parser.add_argument("--now", type=int, default=None, help="override the clock (epoch seconds)")
    parser.add_argument("--report", default=None, help="write a JSON report here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        options = RecomputeOptions(
            mints=tuple(args.mint) if args.mint else None,
            limit=args.limit,
            dry_run=args.dry_run,
            include_price_change=args.include_price_change,
            batch_size=args.batch_size,
            exclude_metrics=tuple(args.exclude_metric or ()),
            only_metrics=tuple(args.only_metric) if args.only_metric else None,
        )
    except (ValueError, InvalidIdentifier) as exc:
        print(f"recompute: {exc}", file=sys.stderr)
        return EXIT_FAILED

    path = Path(args.db) if args.db else db_path()
    conn = None
    try:
        conn = init_db(path)
        result = recompute(conn, options, now=args.now)
    except sqlite3.Error as exc:
        print(f"recompute: database error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        if conn is not None:
            conn.close()

    print(result.summary)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(
                {
                    "job": "recompute",
                    "offline": True,
                    "dry_run": result.dry_run,
                    "computed_at": result.computed_at,
                    "rows_written": result.rows_written,
                    "batches_processed": result.batches_processed,
                    "statuses": result.statuses,
                    "tokens": [
                        {
                            "mint": t.mint,
                            "status": t.status,
                            "detail": t.detail,
                            "metrics": t.metrics,
                            "changes": t.changes,
                        }
                        for t in result.tokens
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"report written to {report_path}")

    return EXIT_OK if result.rows_written or result.dry_run else EXIT_NOTHING


if __name__ == "__main__":
    raise SystemExit(main())
