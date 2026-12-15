"""P8 — the request estimate for one scheduler cycle.

Why this exists: P7's first live cycle spent **691** provider calls against a hand-written
estimate of **538**. The three numbers that were wrong:

* **discover** — 5 pages. Correct.
* **resolve** — "one ``token_pools`` call per unresolved mint" = 20. Wrong: a mint is *paged*, up
  to ``DEFAULT_MAX_PAGES`` pages, and the live run used **53** calls for 42 mints.
* **observe** — 171 due tokens x 3 series = 513. Wrong: ``discover`` runs first in the same cycle,
  so ``resolve`` produced 42 more observable tokens and ``observe`` found **211** (633 calls).

This module derives the same numbers from the database instead of by hand: the job work lists, the
stored pool count per mint, and the discovery/resolution rates measured in recent runs. It makes no
provider request, so it is safe before a live cycle and inside ``--dry-run``.

The estimate is also a budget: ``observe_limit`` is the number of tokens the observe stage may
take this cycle. A token above the limit is not dropped — it stays due and is observed in a later
cycle, newest launch first.
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from typing import Mapping

from backend.config import DEFAULT_DAY_CAP, DEFAULT_HOUR_CAP, DEFAULT_SCHEDULER_DAY_CAP, DEFAULT_SCHEDULER_HOUR_CAP
from backend.jobs.discover import DEFAULT_PAGES
from backend.jobs.observe import (
    DEFAULT_REFRESH_SECONDS,
    ObserveOptions,
    select_work as observe_work,
)
from backend.jobs.pool_records import PAGE_SIZE
from backend.jobs.resolve import (
    DEFAULT_MAX_PAGES,
    ResolveOptions,
    select_work as resolve_work,
)

#: Every observed token costs three series calls: token hour, pool hour, pool day.
SERIES_PER_TOKEN = 3

#: Worst case per token when backward paging probes earlier history: each of the three
#: series may spend its probe budget. The budget guard still stops the run at the cap.
MAX_BACKWARD_CALLS_PER_TOKEN = 12

#: How far back to look for the discovery insert rate and the resolution success share.
HISTORY_DAYS = 7

#: How many recent runs the measured rates average over.
HISTORY_RUNS = 5


@dataclass(frozen=True)
class StageEstimate:
    """One stage's expected provider calls and the reason for the number."""

    job: str
    calls: int
    subjects: int
    note: str | None = None

    def as_dict(self) -> dict:
        return {"calls": self.calls, "subjects": self.subjects, "note": self.note}


@dataclass(frozen=True)
class CycleEstimate:
    """What one cycle is expected to cost, and the observation budget it implies."""

    stages: dict[str, StageEstimate] = field(default_factory=dict)
    tokens_due: int = 0
    tokens_expected_new: int = 0
    resolve_mints: int = 0
    observe_limit: int = 0
    total_calls: int = 0
    hour_used: int = 0
    hour_cap: int = DEFAULT_SCHEDULER_HOUR_CAP
    day_used: int = 0
    day_cap: int = DEFAULT_SCHEDULER_DAY_CAP
    # Global hard limits, kept for reporting and for the on-demand reservation. The estimate
    # plans against the scheduler soft caps above; ``hard_hour_cap`` / ``hard_day_cap`` are the
    # ceilings no caller may cross (1,200/hour, 12,000/day by default).
    hard_hour_cap: int = DEFAULT_HOUR_CAP
    hard_day_cap: int = DEFAULT_DAY_CAP

    @property
    def calls(self) -> dict[str, int]:
        return {job: stage.calls for job, stage in self.stages.items()}

    @property
    def hour_left_after(self) -> int:
        return max(0, self.hour_cap - self.hour_used - self.total_calls)

    @property
    def fits_budget(self) -> bool:
        return (
            self.hour_used + self.total_calls <= self.hour_cap
            and self.day_used + self.total_calls <= self.day_cap
        )

    def summary(self) -> list[str]:
        calls = self.calls
        detail = ", ".join(f"{job} {calls.get(job, 0)}" for job in calls)
        return [
            f"  estimate       {self.total_calls} calls ({detail})",
            f"  estimate       observe {self.observe_limit} tokens"
            f" ({self.tokens_due} due + {self.tokens_expected_new} expected new);"
            f" budget {self.hour_used}/{self.hour_cap} hour,"
            f" {self.hour_left_after} left after estimate",
        ]

    def as_dict(self) -> dict:
        return {
            "stages": {job: stage.as_dict() for job, stage in self.stages.items()},
            "total_calls": self.total_calls,
            "tokens_due": self.tokens_due,
            "tokens_expected_new": self.tokens_expected_new,
            "resolve_mints": self.resolve_mints,
            "observe_limit": self.observe_limit,
            "budget": {
                "hour_used": self.hour_used,
                "hour_cap": self.hour_cap,
                "day_used": self.day_used,
                "day_cap": self.day_cap,
                "hard_hour_cap": self.hard_hour_cap,
                "hard_day_cap": self.hard_day_cap,
                "hour_left_after": self.hour_left_after,
            },
            "fits_budget": self.fits_budget,
        }


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _recent_counters(conn: sqlite3.Connection, job: str, *, now: int, days: int) -> list[dict]:
    rows = conn.execute(
        "SELECT counters FROM ingest_run WHERE job = ? AND outcome IN ('ok', 'partial')"
        " AND started_at >= ? ORDER BY started_at DESC LIMIT ?",
        (job, now - days * 86400, HISTORY_RUNS),
    ).fetchall()
    counters: list[dict] = []
    for row in rows:
        try:
            payload = json.loads(row["counters"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            counters.append(payload)
    return counters


def expected_new_tokens(conn: sqlite3.Connection, *, now: int, days: int = HISTORY_DAYS) -> int:
    """How many newly discovered tokens will probably become observable in this same cycle.

    ``discover`` runs before ``resolve`` and ``observe``, so a cycle observes the tokens it just
    found. This is the term the P7 estimate left out; it is measured from the last few cycles
    (tokens inserted by discovery x the share of considered mints that resolution completes).
    """
    discover = _recent_counters(conn, "discover", now=now, days=days)
    inserted = _mean([float(c.get("tokens_inserted", 0) or 0) for c in discover])

    resolve = _recent_counters(conn, "resolve", now=now, days=days)
    shares = []
    for counters in resolve:
        considered = int(counters.get("mints_considered", 0) or 0)
        resolved = int(counters.get("mints_resolved", 0) or 0)
        if considered > 0:
            shares.append(resolved / considered)
    share = _mean(shares) if shares else 1.0

    return max(0, int(math.ceil(inserted * share)))


def resolve_pages_per_mint(
    conn: sqlite3.Connection, *, now: int, days: int = HISTORY_DAYS
) -> float:
    """Measured pages per mint from recent resolve runs (default 1.0 when there is no history).

    A mint discovery just found has one or two stored pools, but the endpoint pages it like any
    other list; the measured ratio is a better guess than a flat 1 page.
    """
    ratios = []
    for counters in _recent_counters(conn, "resolve", now=now, days=days):
        considered = int(counters.get("mints_considered", 0) or 0)
        calls = int(counters.get("api_calls", 0) or 0)
        if considered > 0 and calls > 0:
            ratios.append(calls / considered)
    return _mean(ratios) if ratios else 1.0


def _pages_for(conn: sqlite3.Connection, mints: list[str], max_pages: int) -> int:
    """Expected ``token_pools`` pages, from the pool rows already stored for each mint."""
    counts: dict[str, int] = {}
    for start in range(0, len(mints), 500):
        chunk = mints[start : start + 500]
        placeholders = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"SELECT mint, count(*) AS n FROM pool WHERE mint IN ({placeholders}) GROUP BY mint",
            chunk,
        ).fetchall()
        for row in rows:
            counts[row["mint"]] = int(row["n"])
    pages = 0
    for mint in mints:
        known = counts.get(mint, 0)
        pages += min(max_pages, max(1, math.ceil(known / PAGE_SIZE)))
    return pages


def _calls_since(conn: sqlite3.Connection, now: int) -> tuple[int, int]:
    """Non-cache provider calls in the last hour and the last day (the client's own rule)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(requested_at >= ? AND cache_hit = 0), 0) AS hour,"
        " COALESCE(SUM(requested_at >= ? AND cache_hit = 0), 0) AS day"
        " FROM api_request",
        (now - 3600, now - 86400),
    ).fetchone()
    return int(row["hour"]), int(row["day"])


def estimate_cycle(
    conn: sqlite3.Connection,
    *,
    now: int,
    due: Mapping[str, bool] | None = None,
    hour_cap: int = DEFAULT_SCHEDULER_HOUR_CAP,
    day_cap: int = DEFAULT_SCHEDULER_DAY_CAP,
    hard_hour_cap: int = DEFAULT_HOUR_CAP,
    hard_day_cap: int = DEFAULT_DAY_CAP,
    resolve_max_pages: int = DEFAULT_MAX_PAGES,
    refresh_seconds: int = DEFAULT_REFRESH_SECONDS,
) -> CycleEstimate:
    """Estimate one cycle's provider calls from the database alone.

    ``due`` says which stages the scheduler will actually run; ``None`` means all four. A stage
    that is not due costs 0. The observe stage is additionally bounded by the remaining hour and
    day budget, and that bound is returned as ``observe_limit``.
    """

    def is_due(job: str) -> bool:
        return True if due is None else bool(due.get(job, False))

    discover_calls = sum(DEFAULT_PAGES.values()) if is_due("discover") else 0

    resolve_mints = resolve_work(conn, ResolveOptions()) if is_due("resolve") else []
    resolve_pages = _pages_for(conn, resolve_mints, resolve_max_pages)
    resolve_subjects = len(resolve_mints)

    due_tokens: list[str] = []
    if is_due("observe"):
        due_tokens = observe_work(
            conn, ObserveOptions(refresh_seconds=refresh_seconds), now=now
        )
    new_tokens = (
        expected_new_tokens(conn, now=now)
        if is_due("discover") and is_due("resolve") and is_due("observe")
        else 0
    )
    planned_tokens = len(due_tokens) + new_tokens
    if new_tokens:
        # P10: discovery adds tokens that resolve must page before observe can see them. The
        # P9 cycle missed this and under-estimated resolve by 35 calls.
        rate = resolve_pages_per_mint(conn, now=now)
        resolve_pages += max(new_tokens, math.ceil(new_tokens * rate))
        resolve_subjects += new_tokens

    hour_used, day_used = _calls_since(conn, now)
    other_calls = discover_calls + resolve_pages
    room = min(
        max(0, hour_cap - hour_used - other_calls),
        max(0, day_cap - day_used - other_calls),
        max(0, hard_hour_cap - hour_used - other_calls),
        max(0, hard_day_cap - day_used - other_calls),
    )
    observe_limit = min(planned_tokens, room // SERIES_PER_TOKEN) if planned_tokens else 0
    # The base cost is three series per token. Backward paging adds only when the first
    # page starts after launch; those extra calls pass the same budget guard, so the
    # estimate keeps the base cost and the run stops at the cap if a probe spends it.
    observe_calls = observe_limit * SERIES_PER_TOKEN
    total_calls = discover_calls + resolve_pages + observe_calls

    stages = {
        "discover": StageEstimate(
            "discover",
            discover_calls,
            discover_calls,
            note="planned feed pages; a cached page costs 0 calls",
        ),
        "resolve": StageEstimate(
            "resolve",
            resolve_pages,
            resolve_subjects,
            note=("pages from stored pool counts plus the mints discovery is expected to add;"
                  " a cached page costs 0 calls"),
        ),
        "observe": StageEstimate(
            "observe",
            observe_calls,
            observe_limit,
            note=("3 series per token; backward paging may add bounded probe calls and the "
              "budget guard stops at the cap; tokens over the limit stay due for the next cycle"),
        ),
        "cohort_snapshot": StageEstimate("cohort_snapshot", 0, 0, note="stored metrics only"),
    }

    return CycleEstimate(
        stages=stages,
        tokens_due=len(due_tokens),
        tokens_expected_new=new_tokens,
        resolve_mints=resolve_subjects,
        observe_limit=observe_limit,
        total_calls=total_calls,
        hour_used=hour_used,
        hour_cap=hour_cap,
        day_used=day_used,
        day_cap=day_cap,
        hard_hour_cap=hard_hour_cap,
        hard_day_cap=hard_day_cap,
    )


__all__ = [
    "CycleEstimate",
    "SERIES_PER_TOKEN",
    "StageEstimate",
    "estimate_cycle",
    "expected_new_tokens",
    "resolve_pages_per_mint",
]
