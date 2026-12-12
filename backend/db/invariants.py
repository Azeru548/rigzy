"""Schema invariants that SQLite constraints cannot express.

The data model (§6) defines nine invariants. Four are enforced by ``CHECK`` / ``PRIMARY KEY``
/ ``FOREIGN KEY`` directly (I2 partly, I3 is deferred to M1, I5 structurally impossible to
express because ``token.canonical_pool`` cannot be a foreign key on itself). The rest are
assertions over data, collected here so that the migrator, the tests and (later) the
ingestion jobs all agree on one definition.

Every check returns violations instead of raising, so a single call reports everything wrong.
No trigger is used: the data model explicitly keeps M0 trigger-free and asserts in tests.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class InvariantViolation:
    code: str
    detail: str

    def __str__(self) -> str:  # pragma: no cover - formatting helper
        return f"{self.code}: {self.detail}"


def check_invariants(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """Return every violated invariant. Empty list means the database is consistent."""
    violations: list[InvariantViolation] = []
    violations.extend(_i2_value_only_when_computed(conn))
    violations.extend(_i4_single_canonical_pool(conn))
    violations.extend(_i5_canonical_pool_exists(conn))
    violations.extend(_i7_candle_subject_resolves(conn))
    violations.extend(_i8_cohort_quartiles_only_when_computed(conn))
    violations.extend(_i9_inactivity_has_window_counts(conn))
    violations.extend(_i10_candle_metrics_have_bucket_counts(conn))
    violations.extend(_computed_metrics_on_excluded_tokens(conn))
    return violations


def _i2_value_only_when_computed(conn: sqlite3.Connection) -> list[InvariantViolation]:
    rows = conn.execute(
        "SELECT mint, metric, horizon FROM metric WHERE status <> 'COMPUTED' AND value IS NOT NULL"
    ).fetchall()
    return [
        InvariantViolation("I2", f"value present on non-COMPUTED metric {r['mint']}/{r['metric']}/{r['horizon']}")
        for r in rows
    ]


def _i4_single_canonical_pool(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """At most one canonical pool per mint, and it is one of the earliest created.

    **Ties.** Spec §4.1 / Phase 1 §4.4 order a ``created_ts`` tie by higher 24h volume and then
    by address. ``pool`` has no volume column (the schema deliberately stores no feed volume), so
    a data check cannot verify the volume step: any pool sharing the earliest timestamp is
    accepted here, and the address step is the resolver's deterministic fallback when no volume is
    known. This is the documented, non-blocking gap between data-model §6 (which describes the
    tie as address-only) and the verified Phase 1 rule; see README, M3.
    """
    violations: list[InvariantViolation] = []
    duplicates = conn.execute(
        "SELECT mint, count(*) AS n FROM pool WHERE relation = 'canonical' GROUP BY mint HAVING n > 1"
    ).fetchall()
    for row in duplicates:
        violations.append(
            InvariantViolation("I4", f"mint {row['mint']} has {row['n']} canonical pools")
        )

    rows = conn.execute(
        """
        SELECT c.mint AS mint, c.address AS chosen, c.created_ts AS chosen_ts,
               m.created_ts AS earliest_ts
        FROM pool c
        JOIN (SELECT mint, MIN(created_ts) AS created_ts FROM pool GROUP BY mint) m
          ON m.mint = c.mint
        WHERE c.relation = 'canonical' AND c.created_ts <> m.created_ts
        """
    ).fetchall()
    for row in rows:
        violations.append(
            InvariantViolation(
                "I4",
                f"mint {row['mint']} canonical pool {row['chosen']} "
                f"(created_ts {row['chosen_ts']}) is not the earliest pool "
                f"(created_ts {row['earliest_ts']})",
            )
        )
    return violations


def _i5_canonical_pool_exists(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """A resolved token's canonical pool must exist, belong to it, and be marked canonical."""
    violations: list[InvariantViolation] = []
    rows = conn.execute(
        """
        SELECT t.mint, t.canonical_pool, p.address, p.mint AS pool_mint, p.relation
        FROM token t
        LEFT JOIN pool p ON p.address = t.canonical_pool
        WHERE t.canonical_pool IS NOT NULL
        """
    ).fetchall()
    for row in rows:
        if row["address"] is None:
            violations.append(
                InvariantViolation("I5", f"token {row['mint']} points at missing pool {row['canonical_pool']}")
            )
        elif row["pool_mint"] != row["mint"]:
            violations.append(
                InvariantViolation(
                    "I5", f"token {row['mint']} canonical pool belongs to {row['pool_mint']}"
                )
            )
        elif row["relation"] != "canonical":
            violations.append(
                InvariantViolation(
                    "I5",
                    f"token {row['mint']} canonical pool {row['canonical_pool']} has relation {row['relation']}",
                )
            )

    # A pool marked canonical that no token points at is an unresolved dangling relation.
    rows = conn.execute(
        """
        SELECT p.address, p.mint FROM pool p
        LEFT JOIN token t ON t.canonical_pool = p.address
        WHERE p.relation = 'canonical' AND t.mint IS NULL
        """
    ).fetchall()
    for row in rows:
        violations.append(
            InvariantViolation(
                "I5", f"pool {row['address']} is canonical but token {row['mint']} does not reference it"
            )
        )
    return violations


def _i7_candle_subject_resolves(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """A candle's subject must be a mint when token-scoped and a pool when pool-scoped."""
    rows = conn.execute(
        """
        SELECT c.series_scope, c.subject
        FROM candle c
        WHERE (c.series_scope = 'token'
               AND NOT EXISTS (SELECT 1 FROM token t WHERE t.mint = c.subject))
           OR (c.series_scope = 'pool'
               AND NOT EXISTS (SELECT 1 FROM pool p WHERE p.address = c.subject))
        """
    ).fetchall()
    return [
        InvariantViolation("I7", f"{r['series_scope']}-scoped candle has unknown subject {r['subject']}")
        for r in rows
    ]


def _i8_cohort_quartiles_only_when_computed(conn: sqlite3.Connection) -> list[InvariantViolation]:
    rows = conn.execute(
        """
        SELECT cell_key FROM cohort_cell
        WHERE status <> 'COMPUTED'
          AND (p25 IS NOT NULL OR p50 IS NOT NULL OR p75 IS NOT NULL OR p90 IS NOT NULL)
        """
    ).fetchall()
    return [
        InvariantViolation("I8", f"cohort cell {r['cell_key']} has quartiles but status <> COMPUTED")
        for r in rows
    ]


def _i9_inactivity_has_window_counts(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """A COMPUTED inactivity metric must retain the observed/expected bucket counts (AC7)."""
    rows = conn.execute(
        """
        SELECT m.mint FROM metric m
        WHERE m.metric = 'inactivity_24h' AND m.status = 'COMPUTED'
          AND (
            NOT EXISTS (SELECT 1 FROM metric_component c
                        WHERE c.mint = m.mint AND c.metric = m.metric AND c.horizon = m.horizon
                          AND c.name = 'observed_buckets')
            OR NOT EXISTS (SELECT 1 FROM metric_component c
                        WHERE c.mint = m.mint AND c.metric = m.metric AND c.horizon = m.horizon
                          AND c.name = 'expected_buckets')
          )
        """
    ).fetchall()
    return [
        InvariantViolation("I9", f"inactivity_24h for {r['mint']} lacks observed/expected bucket counts")
        for r in rows
    ]


def _i10_candle_metrics_have_bucket_counts(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """A COMPUTED candle-derived metric must retain the coverage behind the number (I10).

    The window gate and the coverage gate are what separate "too young" and "bad data" from a
    value, so a row that says COMPUTED without its bucket counts cannot be audited afterwards.
    """
    rows = conn.execute(
        """
        SELECT m.mint, m.metric FROM metric m
        WHERE m.metric IN ('intraday_range','volatility','max_drawdown','time_to_peak')
          AND m.status = 'COMPUTED'
          AND (
            NOT EXISTS (SELECT 1 FROM metric_component c
                        WHERE c.mint = m.mint AND c.metric = m.metric AND c.horizon = m.horizon
                          AND c.name = 'observed_buckets')
            OR NOT EXISTS (SELECT 1 FROM metric_component c
                        WHERE c.mint = m.mint AND c.metric = m.metric AND c.horizon = m.horizon
                          AND c.name = 'expected_buckets')
          )
        """
    ).fetchall()
    return [
        InvariantViolation(
            "I10", f"{r['metric']} for {r['mint']} lacks observed/expected bucket counts"
        )
        for r in rows
    ]


def _computed_metrics_on_excluded_tokens(conn: sqlite3.Connection) -> list[InvariantViolation]:
    """I1: an excluded token is never scored."""
    rows = conn.execute(
        """
        SELECT m.mint, m.metric, m.horizon
        FROM metric m JOIN token t ON t.mint = m.mint
        WHERE t.state = 'EXCLUDED' AND m.status = 'COMPUTED'
        """
    ).fetchall()
    return [
        InvariantViolation(
            "I1", f"excluded token {r['mint']} has a COMPUTED {r['metric']}/{r['horizon']}"
        )
        for r in rows
    ]
