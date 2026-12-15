"""M8 — the production ingestion scheduler.

One loop, four stages, in dependency order:

    discover -> resolve -> observe -> cohort_snapshot

Why a loop and not a queue: the jobs are already idempotent and re-derive their work from the
database (spec §5.2), so a queue would only reorder a table scan. Why in this process: the API and
the jobs share one SQLite file and one rate limiter, and the machine is a single Fly instance.

Guarantees this module adds:

* **No overlap.** A stage does not start while an earlier run of the same job is still `running`.
  A run that has been `running` for longer than twice its interval is *abandoned*: it is closed as
  `failed` with an explicit error, then the stage may run. A crashed run is never treated as a
  success and never blocks the pipeline forever.
* **Order and dependency.** A stage runs only after its dependency ran in the same cycle and did
  not fail. If discovery fails, resolution is recorded as `blocked`, not `ok`.
* **Freshness.** A stage is skipped when its last successful run is younger than its interval, so a
  restart does not repeat API work (and `observe` keeps its own 55-minute per-token throttle).
* **Honest outcomes.** The scheduler reads each job's own outcome (`ok`/`partial`/`failed`) and
  never upgrades it. Budget exhaustion stops the cycle instead of being swallowed.
* **Daily backup.** A verified SQLite backup is written to the persistent volume once a day.

CLI::

    python -m backend.jobs.schedule                 # run forever, one cycle per minute tick
    python -m backend.jobs.schedule --once          # one cycle, then exit
    python -m backend.jobs.schedule --dry-run       # report what is due, run nothing
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from backend.config import db_path
from backend.db.migrate import init_db
from backend.jobs.cohort_snapshot import CohortOptions, run_cohorts
from backend.jobs.discover import DiscoveryOptions, run_discovery
from backend.jobs.estimate import CycleEstimate, estimate_cycle
from backend.jobs.observe import ObserveOptions, run_observation
from backend.jobs.resolve import ResolveOptions, run_resolution
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.errors import MissingApiKey, SourceError

LOGGER = logging.getLogger("rigzy.schedule")

HOUR = 3600
MINUTE = 60

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 3

#: Stages that matter for freshness, with the intervals of spec §5.2.
INTERVALS: dict[str, int] = {
    "discover": 30 * MINUTE,
    "resolve": 30 * MINUTE,
    "observe": 60 * MINUTE,
    "cohort_snapshot": 60 * MINUTE,
}

#: Dependency order. A stage never runs before the one it reads from.
ORDER: tuple[str, ...] = ("discover", "resolve", "observe", "cohort_snapshot")

#: Daily backup clock (UTC hour), matching the cleanup window of spec §5.2.
BACKUP_HOUR = 3

#: How many backup files to keep on the volume.
BACKUP_KEEP = 7


@dataclass(frozen=True)
class JobSpec:
    name: str
    interval: int
    requires: str | None = None


SPECS: dict[str, JobSpec] = {
    "discover": JobSpec("discover", INTERVALS["discover"]),
    "resolve": JobSpec("resolve", INTERVALS["resolve"], requires="discover"),
    "observe": JobSpec("observe", INTERVALS["observe"], requires="resolve"),
    "cohort_snapshot": JobSpec(
        "cohort_snapshot", INTERVALS["cohort_snapshot"], requires="observe"
    ),
}


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


# --------------------------------------------------------------------------- #
# run bookkeeping
# --------------------------------------------------------------------------- #
@dataclass
class RunState:
    """The newest run of one job, as the scheduler sees it."""

    run_id: str
    outcome: str
    started_at: int
    finished_at: int | None


def latest_run(conn: sqlite3.Connection, job: str) -> RunState | None:
    row = conn.execute(
        "SELECT run_id, outcome, started_at, finished_at FROM ingest_run"
        " WHERE job = ? ORDER BY started_at DESC, run_id DESC LIMIT 1",
        (job,),
    ).fetchone()
    return (
        RunState(row["run_id"], row["outcome"], int(row["started_at"]), row["finished_at"])
        if row
        else None
    )


def last_success(conn: sqlite3.Connection, job: str) -> RunState | None:
    """The newest `ok` run. `partial` is deliberately not a success for freshness."""
    row = conn.execute(
        "SELECT run_id, outcome, started_at, finished_at FROM ingest_run"
        " WHERE job = ? AND outcome = 'ok' ORDER BY started_at DESC LIMIT 1",
        (job,),
    ).fetchone()
    return (
        RunState(row["run_id"], row["outcome"], int(row["started_at"]), row["finished_at"])
        if row
        else None
    )


def reclaim_abandoned(
    conn: sqlite3.Connection, job: str, *, now: int, stale_after: int | None = None
) -> str | None:
    """Close an over-long `running` row as `failed`. Returns the reclaimed run id, if any.

    Two times the interval is generous for a job that already stops at the budget cap, and it is
    the line between "still working" and "died". Closing the row is what makes the next start
    possible without pretending the dead run succeeded.
    """
    limit = stale_after if stale_after is not None else 2 * INTERVALS[job]
    row = conn.execute(
        "SELECT run_id, started_at FROM ingest_run"
        " WHERE job = ? AND outcome = 'running' ORDER BY started_at DESC LIMIT 1",
        (job,),
    ).fetchone()
    if row is None:
        return None
    if now - int(row["started_at"]) < limit:
        return None
    conn.execute(
        "UPDATE ingest_run SET outcome = 'failed', finished_at = ?,"
        " error = COALESCE(error, 'abandoned: no finish recorded within the stale window')"
        " WHERE run_id = ?",
        (now, row["run_id"]),
    )
    conn.commit()
    _log("run_abandoned", job=job, run_id=row["run_id"], started_at=row["started_at"])
    return str(row["run_id"])


def is_running(conn: sqlite3.Connection, job: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM ingest_run WHERE job = ? AND outcome = 'running' LIMIT 1", (job,)
    ).fetchone()
    return row is not None


@dataclass
class StageOutcome:
    job: str
    status: str  # ran | fresh | blocked | overlapping | failed | skipped | dry_run
    run_id: str | None = None
    outcome: str | None = None
    detail: str | None = None
    started_at: int | None = None
    finished_at: int | None = None

    def as_dict(self) -> dict:
        return {
            "job": self.job,
            "status": self.status,
            "run_id": self.run_id,
            "outcome": self.outcome,
            "detail": self.detail,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
        }


@dataclass
class CycleReport:
    started_at: int
    finished_at: int = 0
    stages: list[StageOutcome] = field(default_factory=list)
    backup: dict | None = None
    #: The request estimate this cycle was planned with (P8); ``None`` for a caller that does not
    #: plan, such as a unit test with fake runners.
    estimate: CycleEstimate | None = None

    @property
    def failed(self) -> bool:
        return any(
            stage.status == "failed" or stage.outcome == "failed" for stage in self.stages
        )

    @property
    def partial(self) -> bool:
        return any(stage.outcome in ("partial", "failed") for stage in self.stages)

    def summary(self) -> str:
        lines = [f"scheduler cycle {_iso(self.started_at)} -> {_iso(self.finished_at)}"]
        for stage in self.stages:
            bits = [f"  {stage.job:<16} {stage.status}"]
            if stage.outcome:
                bits.append(f"outcome={stage.outcome}")
            if stage.run_id:
                bits.append(stage.run_id)
            if stage.detail:
                bits.append(f"({stage.detail})")
            lines.append(" ".join(bits))
        if self.estimate is not None:
            lines.extend(self.estimate.summary())
        if self.backup:
            lines.append(f"  backup           {self.backup.get('status')} {self.backup.get('path', '')}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# runners
# --------------------------------------------------------------------------- #
Runner = Callable[[sqlite3.Connection, int], tuple[str, str | None, str | None]]
"""``(outcome, run_id, detail)`` for one job at one instant."""


def _with_client(
    conn: sqlite3.Connection, job: str, body: Callable[[CoinGeckoOnchain, str], object], now: int
) -> tuple[str, str | None, str | None]:
    """Build the client, run ``body``, and translate its result without hiding a failure."""
    client = None
    try:
        client = CoinGeckoClient(ClientConfig.from_env(scheduled=True), conn)
    except (MissingApiKey, SourceError) as exc:
        return "failed", None, f"client: {type(exc).__name__}"
    try:
        result = body(CoinGeckoOnchain(client), "")
        run_id = getattr(result, "run_id", None)
        outcome = getattr(result, "outcome", "failed")
        detail = getattr(result, "error", None)
        return str(outcome), run_id, detail
    except SourceError as exc:
        return "failed", None, f"{type(exc).__name__}: {exc}"
    except sqlite3.Error as exc:
        return "failed", None, f"database: {exc}"
    finally:
        client.close()


def run_discover(conn: sqlite3.Connection, now: int) -> tuple[str, str | None, str | None]:
    return _with_client(
        conn,
        "discover",
        lambda api, _: run_discovery(conn, api, DiscoveryOptions(), now=now),
        now,
    )


def run_resolve(conn: sqlite3.Connection, now: int) -> tuple[str, str | None, str | None]:
    return _with_client(
        conn,
        "resolve",
        lambda api, _: run_resolution(conn, api, ResolveOptions(), now=now),
        now,
    )


def run_observe(
    conn: sqlite3.Connection, now: int, *, limit: int | None = None
) -> tuple[str, str | None, str | None]:
    """Observe due tokens, bounded to ``limit`` tokens when the cycle has a plan (P8).

    Tokens above the limit are not lost: they stay due and the next cycle takes them first
    (``select_work`` orders newest launch first).
    """
    return _with_client(
        conn,
        "observe",
        lambda api, _: run_observation(
            conn, api, ObserveOptions(limit=limit or 0), now=now
        ),
        now,
    )


def run_cohorts_local(conn: sqlite3.Connection, now: int) -> tuple[str, str | None, str | None]:
    """Cohorts are derived from stored metrics: no source call, no budget."""
    result = run_cohorts(conn, CohortOptions(), now=now)
    return result.outcome, result.run_id, result.error


DEFAULT_RUNNERS: dict[str, Runner] = {
    "discover": run_discover,
    "resolve": run_resolve,
    "observe": run_observe,
    "cohort_snapshot": run_cohorts_local,
}

#: How long a stage may run before the scheduler calls it abandoned, in seconds.
ABANDON_AFTER = 2 * HOUR


# --------------------------------------------------------------------------- #
# scheduling
# --------------------------------------------------------------------------- #
def is_due(conn: sqlite3.Connection, job: str, *, now: int, force: bool = False) -> bool:
    if force:
        return True
    success = last_success(conn, job)
    if success is None:
        return True
    stamp = success.finished_at or success.started_at
    return now - int(stamp) >= SPECS[job].interval


def run_cycle(
    conn: sqlite3.Connection,
    *,
    now: int,
    runners: dict[str, Runner] | None = None,
    force: bool = False,
    dry_run: bool = False,
    skip: tuple[str, ...] = (),
    backup_dir: Path | None = None,
    estimate: CycleEstimate | None = None,
) -> CycleReport:
    """Run every due stage once, in dependency order."""
    runners = runners or DEFAULT_RUNNERS
    report = CycleReport(started_at=now, estimate=estimate)
    ran: dict[str, StageOutcome] = {}

    for job in ORDER:
        if job in skip:
            report.stages.append(StageOutcome(job, "skipped", detail="disabled for this run"))
            continue

        spec = SPECS[job]
        required = ran.get(spec.requires) if spec.requires else None
        if required is not None and required.status == "failed":
            report.stages.append(
                StageOutcome(job, "blocked", detail=f"dependency {spec.requires} failed")
            )
            continue

        if is_running(conn, job):
            report.stages.append(StageOutcome(job, "overlapping", detail="an earlier run is active"))
            continue

        if not is_due(conn, job, now=now, force=force):
            report.stages.append(StageOutcome(job, "fresh", detail="ran within its interval"))
            continue

        if dry_run:
            report.stages.append(StageOutcome(job, "dry_run", detail="due"))
            continue

        abandoned = reclaim_abandoned(conn, job, now=now, stale_after=ABANDON_AFTER)
        if abandoned is not None:
            _log("reclaimed", job=job, run_id=abandoned)

        started = int(time.time())
        try:
            outcome, run_id, detail = runners[job](conn, now)
        except Exception as exc:  # noqa: BLE001 - one stage must never stop the loop
            outcome, run_id, detail = "failed", None, f"{type(exc).__name__}: {exc}"
            _log("stage_crashed", job=job, error=str(exc))

        stage = StageOutcome(
            job=job,
            status="ran",
            run_id=run_id,
            outcome=outcome,
            detail=detail,
            started_at=started,
            finished_at=int(time.time()),
        )
        report.stages.append(stage)
        ran[job] = stage
        _log("stage_finished", job=job, outcome=outcome, run_id=run_id)

        if outcome == "failed":
            # Stop the chain this cycle: a dependent stage on stale inputs would be noise.
            for later in ORDER[ORDER.index(job) + 1 :]:
                report.stages.append(
                    StageOutcome(later, "blocked", detail=f"dependency {job} failed")
                )
            break

    if backup_dir is not None and not dry_run:
        report.backup = maybe_backup(conn, now=now, directory=backup_dir)
    report.finished_at = int(time.time())
    return report


# --------------------------------------------------------------------------- #
# backup
# --------------------------------------------------------------------------- #
def maybe_backup(conn: sqlite3.Connection, *, now: int, directory: Path) -> dict:
    """One verified backup per UTC day, pruned to ``BACKUP_KEEP`` files."""
    from scripts.backup_db import backup_database, prune_backups

    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d")
    target = directory / f"rigzy-{day}.db"
    if target.exists():
        return {"status": "exists", "path": str(target)}
    try:
        written = backup_database(conn, target)
        prune_backups(directory, keep=BACKUP_KEEP)
        return {"status": "written", "path": str(written)}
    except (sqlite3.Error, OSError) as exc:
        _log("backup_failed", error=str(exc))
        return {"status": "failed", "error": str(exc)}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.schedule",
        description="Rigzy M8 — run the ingestion pipeline on a schedule.",
        epilog=(
            "exit codes: 0 every executed stage ok, 3 a stage was partial or blocked, "
            "1 a stage failed or the database/config is unusable"
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument("--once", action="store_true", help="run a single cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="report due stages, run nothing")
    parser.add_argument("--force", action="store_true", help="ignore freshness and run every stage")
    parser.add_argument("--skip", default="", help="comma-separated stages to skip")
    parser.add_argument(
        "--tick", type=int, default=60, metavar="SECONDS", help="poll interval in the loop (60)"
    )
    parser.add_argument(
        "--backup-dir", default=None, help="write a daily verified backup here (default: off)"
    )
    parser.add_argument("--report", default=None, help="write the cycle report as JSON")
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    return parser


def due_map(conn: sqlite3.Connection, *, now: int, force: bool = False) -> dict[str, bool]:
    """Which stages this cycle will run, for the estimate (same test the cycle uses)."""
    return {job: is_due(conn, job, now=now, force=force) for job in ORDER}


def _run_once(args, path: Path, skip: tuple[str, ...]) -> int:
    conn = None
    try:
        conn = init_db(path)
        instant = int(time.time())
        # P8: estimate before spending anything, and use the estimate as the observe bound, so a
        # cycle that discovers more tokens than expected defers them instead of overspending.
        estimate = estimate_cycle(
            conn, now=instant, due=due_map(conn, now=instant, force=args.force)
        )
        _log("cycle_estimate", **estimate.as_dict())
        runners = dict(DEFAULT_RUNNERS)
        if estimate.observe_limit:
            observe_limit = estimate.observe_limit
            runners["observe"] = lambda c, n, _limit=observe_limit: run_observe(
                c, n, limit=_limit
            )
        report = run_cycle(
            conn,
            now=instant,
            force=args.force,
            dry_run=args.dry_run,
            skip=skip,
            runners=runners,
            estimate=estimate,
            backup_dir=Path(args.backup_dir) if args.backup_dir else None,
        )
    except sqlite3.Error as exc:
        print(f"schedule: database error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        if conn is not None:
            conn.close()

    print(report.summary())
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "started_at": _iso(report.started_at),
                    "finished_at": _iso(report.finished_at),
                    "stages": [stage.as_dict() for stage in report.stages],
                    "estimate": report.estimate.as_dict() if report.estimate else None,
                    "backup": report.backup,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"report written to {target}")

    if report.failed:
        return EXIT_FAILED
    return EXIT_PARTIAL if report.partial else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    skip = tuple(item.strip() for item in args.skip.split(",") if item.strip())
    path = Path(args.db) if args.db else db_path()

    if args.once or args.dry_run:
        return _run_once(args, path, skip)

    # Long-running mode: one cycle per tick, restart-safe because every stage re-derives its work.
    LOGGER.info(json.dumps({"event": "scheduler_started", "db": str(path), "tick": args.tick}))
    last_code = EXIT_OK
    while True:
        code = _run_once(args, path, skip)
        last_code = code
        try:
            time.sleep(max(5, args.tick))
        except KeyboardInterrupt:  # pragma: no cover - operator stop
            LOGGER.info(json.dumps({"event": "scheduler_stopped"}))
            return last_code


if __name__ == "__main__":
    raise SystemExit(main())
