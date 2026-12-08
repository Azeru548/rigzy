"""Shared plumbing for the ingest jobs: transactions, run ids, flags, ledger totals.

The jobs differ in what they do, not in how they record it, so these live in one place:

* :func:`tx` — ``BEGIN IMMEDIATE`` / commit / rollback, so a failed unit leaves no half-write.
* :func:`claim_run_id` — a finished run id is never reused; a *crashed* one (still ``running``)
  is, which is the data-model §5 rule ("a job that dies mid-run can be re-entered and its run row
  reused instead of double-counted"). Without this a second run in the same 30-minute window
  overwrites the previous run's counters, which is exactly the kind of quiet data loss the run
  ledger exists to prevent.
* :func:`set_flag` — ``token_flag`` upsert that keeps ``first_seen_at``.
* :func:`ledger_counts` — calls and cache hits for one run, from ``api_request``.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from typing import Iterator


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def claim_run_id(conn: sqlite3.Connection, base: str, *, limit: int = 50) -> str:
    """Return ``base`` when it is free or still running, else the next free ``base-N``."""
    candidate = base
    for suffix in range(1, limit + 1):
        row = conn.execute(
            "SELECT outcome FROM ingest_run WHERE run_id = ?", (candidate,)
        ).fetchone()
        if row is None or row["outcome"] == "running":
            return candidate
        candidate = f"{base}-{suffix + 1}"
    return f"{base}-{uuid.uuid4().hex[:6]}"


def set_flag(
    conn: sqlite3.Connection, mint: str, flag: str, detail: str | None, now: int
) -> None:
    conn.execute(
        "INSERT INTO token_flag (mint, flag, detail, first_seen_at, last_seen_at)"
        " VALUES (?,?,?,?,?)"
        " ON CONFLICT(mint, flag) DO UPDATE SET"
        "   detail = excluded.detail, last_seen_at = excluded.last_seen_at",
        (mint, flag, detail, now, now),
    )


def ledger_counts(conn: sqlite3.Connection, run_id: str) -> tuple[int, int]:
    """``(network calls, cache hits)`` for one run."""
    row = conn.execute(
        "SELECT COALESCE(SUM(cache_hit = 0), 0) AS calls,"
        " COALESCE(SUM(cache_hit = 1), 0) AS hits"
        " FROM api_request WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    return int(row["calls"]), int(row["hits"])


__all__ = ["tx", "claim_run_id", "set_flag", "ledger_counts"]
