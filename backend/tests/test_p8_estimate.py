"""P8 — the cycle request estimate.

These tests use the real migrator and real work lists; no provider is called anywhere.
"""

from __future__ import annotations

import json
import sqlite3

from backend.jobs.discover import DEFAULT_PAGES
from backend.jobs.estimate import estimate_cycle, expected_new_tokens
from backend.tests.helpers import DAY, LAUNCH_TS, MINT, POOL, add_pool, add_token

#: Two days after launch: recent enough to observe.
NOW = LAUNCH_TS + 2 * DAY


def _resolved_token(conn: sqlite3.Connection) -> None:
    add_token(conn, MINT, launch_ts=LAUNCH_TS, state="RESOLVED")
    add_pool(conn, POOL, mint=MINT, relation="canonical")
    conn.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))


def _discover_run(conn: sqlite3.Connection, *, run_id: str, inserted: int) -> None:
    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, finished_at, outcome, counters)"
        " VALUES (?, 'discover', ?, ?, 'ok', ?)",
        (run_id, NOW - 1800, NOW - 1790, json.dumps({"tokens_inserted": inserted})),
    )


def _resolve_run(
    conn: sqlite3.Connection, *, run_id: str, considered: int, resolved: int, calls: int = 0
) -> None:
    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, finished_at, outcome, counters)"
        " VALUES (?, 'resolve', ?, ?, 'ok', ?)",
        (
            run_id,
            NOW - 1700,
            NOW - 1690,
            json.dumps(
                {
                    "mints_considered": considered,
                    "mints_resolved": resolved,
                    "api_calls": calls,
                }
            ),
        ),
    )


def test_an_empty_database_costs_only_the_discovery_pages(db: sqlite3.Connection) -> None:
    estimate = estimate_cycle(db, now=NOW)

    assert estimate.calls == {
        "discover": sum(DEFAULT_PAGES.values()),
        "resolve": 0,
        "observe": 0,
        "cohort_snapshot": 0,
    }
    assert estimate.tokens_due == 0 and estimate.observe_limit == 0
    assert estimate.total_calls == 5
    assert estimate.fits_budget is True


def test_a_due_token_costs_three_series_calls(db: sqlite3.Connection) -> None:
    _resolved_token(db)

    estimate = estimate_cycle(db, now=NOW)

    assert estimate.tokens_due == 1 and estimate.observe_limit == 1
    assert estimate.calls["observe"] == 3
    assert estimate.total_calls == 5 + 3


def test_the_estimate_is_bounded_by_the_remaining_hour_budget(db: sqlite3.Connection) -> None:
    _resolved_token(db)

    # Five discovery pages and no room for a series call: the token is deferred, not run.
    estimate = estimate_cycle(db, now=NOW, hour_cap=6)

    assert estimate.observe_limit == 0
    assert estimate.calls["observe"] == 0
    assert estimate.total_calls == 5


def test_a_stage_that_is_not_due_costs_nothing(db: sqlite3.Connection) -> None:
    estimate = estimate_cycle(
        db,
        now=NOW,
        due={"discover": False, "resolve": False, "observe": False, "cohort_snapshot": False},
    )

    assert estimate.total_calls == 0
    assert estimate.observe_limit == 0


def test_expected_new_tokens_uses_the_measured_rates(db: sqlite3.Connection) -> None:
    _discover_run(db, run_id="discover-1", inserted=40)
    _resolve_run(db, run_id="resolve-1", considered=10, resolved=9)

    assert expected_new_tokens(db, now=NOW) == 36  # 40 x 0.9


def test_the_resolve_estimate_includes_the_mints_discovery_will_add(
    db: sqlite3.Connection,
) -> None:
    """P10: P9's resolve estimate was 20 and the stage spent 55, because discovery ran first."""
    _discover_run(db, run_id="discover-1", inserted=40)
    _resolve_run(db, run_id="resolve-1", considered=10, resolved=9, calls=12)

    estimate = estimate_cycle(db, now=NOW)

    # 36 expected new mints x 1.2 measured pages per mint, rounded up.
    assert estimate.resolve_mints == 36
    assert estimate.calls["resolve"] == 44
    assert estimate.calls["observe"] == 3 * (estimate.tokens_due + 36)


def test_expected_new_tokens_is_zero_without_history(db: sqlite3.Connection) -> None:
    assert expected_new_tokens(db, now=NOW) == 0


def test_the_estimate_is_serialisable_for_the_cycle_report(db: sqlite3.Connection) -> None:
    payload = estimate_cycle(db, now=NOW).as_dict()

    assert payload["total_calls"] == 5
    assert payload["budget"]["hour_cap"] >= 1
    assert set(payload["stages"]) == {"discover", "resolve", "observe", "cohort_snapshot"}
