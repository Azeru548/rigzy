"""Offline recomputation of the P1 candle-derived metrics from stored candles.

Why this exists: the four P1 metrics are derived data. They can be rebuilt from ``candle`` rows
alone, and the data model says so (§1 rule 6: derived data is recomputable). This job is the
controlled way to do it — for a database whose ``observe`` runs predate the metric, or after a
formula fix — **without a network request and without spending a credit**.

Safety rules this module keeps:

* It never constructs a client, never reads an API key and never imports the transport. The only
  input is the ``candle`` table, so it cannot make a request even by accident.
* It writes only ``metric`` and ``metric_component`` rows for ``intraday_range``, ``volatility``,
  ``max_drawdown`` and ``time_to_peak``. It never inserts, updates or deletes a candle, a token or
  a pool.
* It writes no ``ingest_run`` row, because no run happened: a value produced here has a source
  ``bucket_ts`` and a ``computed_at``, and an **unchanged** ``retrieved_at``/``run_id`` from the
  observation that actually fetched the candles (``NULL`` when there never was one).
* ``--dry-run`` computes and reports without writing anything.

The value is computed with the same engine function and the same token/pool scope rule as
``observe``, so a recomputed row and an observed row are the same kind of fact.

CLI::

    python -m backend.jobs.recompute --db var/soak/m8_soak.db --dry-run
    python -m backend.jobs.recompute --mint <MINT> --limit 5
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
    HOUR,
    MetricResult,
    ObservedCandle,
    intraday_range,
    max_drawdown,
    pool_price_source,
    series_mismatch,
    time_to_peak,
    volatility,
)
from backend.jobs.observe import _load_candles, _upsert_metric
from backend.sources.endpoints import InvalidIdentifier, validate_identifier

#: The metric names this job may write. Nothing else is touched.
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

    def __post_init__(self) -> None:
        if self.limit < 0:
            raise ValueError("limit must be >= 0 (0 means no bound)")
        for mint in self.mints or ():
            validate_identifier(mint, "mint")


@dataclass
class TokenReport:
    mint: str
    status: str  # recomputed | dry_run | skipped
    detail: str | None = None
    metrics: dict[str, str] = field(default_factory=dict)


@dataclass
class RecomputeResult:
    dry_run: bool
    computed_at: int
    tokens: list[TokenReport] = field(default_factory=list)
    rows_written: int = 0
    statuses: dict[str, dict[str, int]] = field(default_factory=dict)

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
                + (" (dry-run)" if self.dry_run else ""),
                f"  statuses  {bits or '-'}",
            ]
        )


WORK_SQL = """
SELECT mint, launch_ts, canonical_pool
FROM token
WHERE state IN ('RESOLVED', 'OBSERVING', 'FROZEN')
ORDER BY launch_ts DESC, mint ASC
"""


def _select(conn: sqlite3.Connection, options: RecomputeOptions) -> list[sqlite3.Row]:
    if options.mints is not None:
        wanted = list(dict.fromkeys(options.mints))
        rows = conn.execute(
            f"SELECT mint, launch_ts, canonical_pool FROM token WHERE mint IN"
            f" ({','.join('?' * len(wanted))}) ORDER BY launch_ts DESC",
            wanted,
        ).fetchall()
        return rows
    rows = conn.execute(WORK_SQL).fetchall()
    return rows[: options.limit] if options.limit else rows


def _stored_provenance(
    conn: sqlite3.Connection, mint: str, metric: str
) -> tuple[int | None, str | None]:
    """The retrieval time and run already recorded for a row, so they are never overwritten.

    An offline recompute did not fetch anything. Keeping the original provenance keeps "when was
    this read from the source" separate from "when was this number calculated".
    """
    row = conn.execute(
        "SELECT retrieved_at, run_id FROM metric WHERE mint = ? AND metric = ? AND horizon = ''",
        (mint, metric),
    ).fetchone()
    if row is None:
        return None, None
    return row["retrieved_at"], row["run_id"]


def recompute(
    conn: sqlite3.Connection,
    options: RecomputeOptions | None = None,
    *,
    now: int | None = None,
) -> RecomputeResult:
    """Recompute the four P1 metrics for the selected tokens. No network, ever."""
    options = options or RecomputeOptions()
    computed_at = int(now if now is not None else time.time())
    result = RecomputeResult(dry_run=options.dry_run, computed_at=computed_at)

    for row in _select(conn, options):
        mint = row["mint"]
        launch_ts = int(row["launch_ts"])
        pool = row["canonical_pool"]
        start = launch_ts - (launch_ts % HOUR)

        token_hour: list[ObservedCandle] = _load_candles(
            conn, "token", mint, "hour", start_ts=start, end_ts=computed_at
        )
        if not token_hour:
            # No stored candle, so there is nothing to recompute and nothing to claim.
            result.tokens.append(
                TokenReport(mint=mint, status="skipped", detail="no stored hourly candles")
            )
            continue

        pool_hour: list[ObservedCandle] = []
        if pool:
            pool_hour = _load_candles(
                conn, "pool", pool, "hour", start_ts=start, end_ts=computed_at
            )

        exceeded, _delta, _bucket, compared, token_buckets = series_mismatch(
            token_hour, pool_hour, launch_ts=launch_ts, now=computed_at
        )
        use_pool = pool_price_source(
            exceeded=exceeded, compared=compared, token_buckets=token_buckets
        )
        scope = "pool" if use_pool and pool_hour else "token"
        series = pool_hour if scope == "pool" else token_hour

        report = TokenReport(mint=mint, status="dry_run" if options.dry_run else "recomputed")
        for name, function in FUNCTIONS:
            metric_result = function(series, launch_ts=launch_ts, now=computed_at)
            report.metrics[name] = metric_result.status
            result.statuses.setdefault(name, {})
            result.statuses[name][metric_result.status] = (
                result.statuses[name].get(metric_result.status, 0) + 1
            )
            if options.dry_run:
                continue
            retrieved_at, run_id = _stored_provenance(conn, mint, name)
            _upsert_metric(
                conn,
                mint,
                name,
                "",
                metric_result,
                series_scope=scope,
                retrieved_at=retrieved_at,
                now=computed_at,
                run_id=run_id,
            )
            result.rows_written += 1
        result.tokens.append(report)

    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.recompute",
        description=(
            "Recompute the P1 candle metrics from stored candles. Offline: no request, no credit."
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH)")
    parser.add_argument(
        "--mint", action="append", default=None, metavar="MINT", help="recompute only this mint"
    )
    parser.add_argument("--limit", type=int, default=0, metavar="N", help="at most N tokens")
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
        )
    except (ValueError, InvalidIdentifier) as exc:
        print(f"recompute: {exc}", file=sys.stderr)
        return EXIT_FAILED

    path = Path(args.db) if args.db else db_path()
    conn = None
    try:
        conn = init_db(path)
        result = recompute(conn, options, now=args.now)
        if not args.dry_run:
            conn.commit()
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
                    "statuses": result.statuses,
                    "tokens": [
                        {"mint": t.mint, "status": t.status, "metrics": t.metrics}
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
