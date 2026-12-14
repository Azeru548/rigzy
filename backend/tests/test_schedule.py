"""M8 scheduler tests: order, freshness, overlap, abandoned runs, dependency failures, backup.

The runners are fakes, but every run row is real and every check goes through the real
`ingest_run` table, because that table is the scheduler's only memory.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from backend.jobs.estimate import estimate_cycle
from backend.jobs.schedule import (
    ABANDON_AFTER,
    HOUR,
    ORDER,
    CycleReport,
    StageOutcome,
    due_map,
    is_due,
    latest_run,
    reclaim_abandoned,
    run_cycle,
)

NOW = int(datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc).timestamp())


def _runners(calls: list[str], outcomes: dict[str, str] | None = None):
    """Fake stages that record a real run row, so freshness works between cycles."""
    outcomes = outcomes or {}

    def make(job: str):
        def run(conn: sqlite3.Connection, now: int):
            calls.append(job)
            outcome = outcomes.get(job, "ok")
            run_id = f"{job}-{now}"
            conn.execute(
                "INSERT INTO ingest_run (run_id, job, started_at, finished_at, outcome)"
                " VALUES (?,?,?,?,?)",
                (run_id, job, now, now, outcome),
            )
            conn.commit()
            return outcome, run_id, None

        return run

    return {job: make(job) for job in ORDER}


def _stages(report: CycleReport) -> dict[str, StageOutcome]:
    return {stage.job: stage for stage in report.stages}


def test_the_cycle_report_carries_the_pre_cycle_estimate(file_db: sqlite3.Connection) -> None:
    runtime = due_map(file_db, now=NOW)
    estimate = estimate_cycle(file_db, now=NOW, due=runtime)

    report = run_cycle(file_db, now=NOW, runners=_runners([]), estimate=estimate)

    assert report.estimate is not None
    assert report.estimate.total_calls == 5  # an empty database: discovery pages only
    assert "estimate" in report.summary()


def test_a_cycle_runs_every_stage_in_dependency_order(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    report = run_cycle(file_db, now=NOW, runners=_runners(calls))

    assert calls == ["discover", "resolve", "observe", "cohort_snapshot"]
    assert all(stage.status == "ran" for stage in report.stages)
    assert all(stage.outcome == "ok" for stage in report.stages)
    assert report.failed is False and report.partial is False


def test_a_fresh_stage_is_not_run_again(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    runners = _runners(calls)
    run_cycle(file_db, now=NOW, runners=runners)

    calls.clear()
    report = run_cycle(file_db, now=NOW + 60, runners=runners)

    assert calls == []
    assert {stage.status for stage in report.stages} == {"fresh"}


def test_a_stage_becomes_due_after_its_interval(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    runners = _runners(calls)
    run_cycle(file_db, now=NOW, runners=runners)

    calls.clear()
    run_cycle(file_db, now=NOW + 31 * 60, runners=runners)

    # discover and resolve tick every 30 minutes; observe and cohort every 60.
    assert calls == ["discover", "resolve"]


def test_a_running_stage_is_not_started_twice(file_db: sqlite3.Connection) -> None:
    file_db.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome)"
        " VALUES ('discover-live', 'discover', ?, 'running')",
        (NOW - 60,),
    )
    file_db.commit()
    calls: list[str] = []
    report = run_cycle(file_db, now=NOW, runners=_runners(calls))

    assert "discover" not in calls
    assert _stages(report)["discover"].status == "overlapping"
    assert calls == ["resolve", "observe", "cohort_snapshot"]


def test_an_abandoned_run_is_closed_as_failed_before_the_stage_restarts(
    file_db: sqlite3.Connection,
) -> None:
    file_db.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome)"
        " VALUES ('discover-dead', 'discover', ?, 'running')",
        (NOW - ABANDON_AFTER - 60,),
    )
    file_db.commit()

    reclaimed = reclaim_abandoned(file_db, "discover", now=NOW, stale_after=ABANDON_AFTER)

    assert reclaimed == "discover-dead"
    row = file_db.execute(
        "SELECT outcome, finished_at, error FROM ingest_run WHERE run_id = 'discover-dead'"
    ).fetchone()
    assert row["outcome"] == "failed"
    assert row["finished_at"] == NOW
    assert "abandoned" in row["error"]


def test_a_young_running_row_is_left_alone(file_db: sqlite3.Connection) -> None:
    file_db.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome)"
        " VALUES ('discover-live', 'discover', ?, 'running')",
        (NOW - 120,),
    )
    file_db.commit()

    assert reclaim_abandoned(file_db, "discover", now=NOW, stale_after=ABANDON_AFTER) is None
    assert latest_run(file_db, "discover").outcome == "running"


def test_a_failed_stage_blocks_the_rest_of_the_cycle(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    report = run_cycle(file_db, now=NOW, runners=_runners(calls, {"discover": "failed"}))

    stages = _stages(report)
    assert calls == ["discover"]
    assert stages["discover"].status == "ran" and stages["discover"].outcome == "failed"
    assert stages["resolve"].status == "blocked"
    assert stages["observe"].status == "blocked"
    assert report.failed is True


def test_a_crashing_stage_is_failed_and_the_loop_survives(file_db: sqlite3.Connection) -> None:
    def explode(conn: sqlite3.Connection, now: int):
        raise RuntimeError("boom")

    runners = _runners([])
    runners["observe"] = explode
    report = run_cycle(file_db, now=NOW, runners=runners)

    stages = _stages(report)
    assert stages["observe"].status == "ran"
    assert stages["observe"].outcome == "failed"
    assert "RuntimeError" in (stages["observe"].detail or "")
    assert stages["cohort_snapshot"].status == "blocked"


def test_a_partial_stage_is_reported_as_partial(file_db: sqlite3.Connection) -> None:
    report = run_cycle(file_db, now=NOW, runners=_runners([], {"resolve": "partial"}))

    assert report.partial is True and report.failed is False
    assert _stages(report)["resolve"].outcome == "partial"


def test_dry_run_runs_nothing(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    report = run_cycle(file_db, now=NOW, runners=_runners(calls), dry_run=True)

    assert calls == []
    assert {stage.status for stage in report.stages} == {"dry_run"}
    assert file_db.execute("SELECT count(*) FROM ingest_run").fetchone()[0] == 0


def test_skip_disables_a_stage(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    run_cycle(file_db, now=NOW, runners=_runners(calls), skip=("cohort_snapshot",))

    assert calls == ["discover", "resolve", "observe"]


def test_force_ignores_freshness(file_db: sqlite3.Connection) -> None:
    calls: list[str] = []
    runners = _runners(calls)
    run_cycle(file_db, now=NOW, runners=runners)

    calls.clear()
    run_cycle(file_db, now=NOW + 30, runners=runners, force=True)

    assert calls == list(ORDER)


def test_a_partial_run_does_not_count_as_fresh(file_db: sqlite3.Connection) -> None:
    file_db.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, finished_at, outcome)"
        " VALUES ('discover-1', 'discover', ?, ?, 'partial')",
        (NOW - 60, NOW - 50),
    )
    file_db.commit()

    assert is_due(file_db, "discover", now=NOW) is True


def test_the_daily_backup_is_written_once_and_verified(
    file_db: sqlite3.Connection, tmp_path: Path
) -> None:
    backup_dir = tmp_path / "backups"

    report = run_cycle(
        file_db, now=NOW, runners=_runners([]), backup_dir=backup_dir
    )
    assert report.backup is not None and report.backup["status"] == "written"

    written = Path(report.backup["path"])
    assert written.exists()
    copy = sqlite3.connect(str(written))
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("PRAGMA user_version").fetchone()[0] >= 1
    finally:
        copy.close()

    again = run_cycle(
        file_db, now=NOW + 60, runners=_runners([]), backup_dir=backup_dir
    )
    assert again.backup is not None and again.backup["status"] == "exists"


def test_runs_recorded_by_the_scheduler_are_visible_to_health(
    file_db: sqlite3.Connection,
) -> None:
    """The scheduler's rows are the health endpoint's only input."""
    from backend.app import ingestion

    stamp = int(time.time())
    run_cycle(file_db, now=stamp, runners=_runners([]))
    payload = ingestion(file_db, now=stamp + 30)

    assert payload.ok is True
    assert payload.status == "healthy"
    for job in ORDER:
        assert payload.jobs[job].last_completed is not None
        assert payload.jobs[job].status == "fresh"
