"""Relationships, cascades and the invariants SQLite cannot express."""

from __future__ import annotations

import sqlite3

import pytest

from backend.db.invariants import check_invariants
from backend.tests.helpers import (
    LAUNCH_HOUR,
    LAUNCH_TS,
    MINT,
    MINT_B,
    POOL,
    POOL_B,
    POOL_C,
    add_candle,
    add_component,
    add_metric,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)

HOUR = 3600


def _codes(conn: sqlite3.Connection) -> list[str]:
    return [v.code for v in check_invariants(conn)]


# --- referential behaviour ---------------------------------------------------


def test_pool_requires_an_existing_token(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        add_pool(db, mint="UnknownMint111111111111111111111111111111")


def test_deleting_a_token_cascades_pools_metrics_flags_and_components(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, pool = add_token_with_pool(db)
    add_metric(db)
    add_component(db)
    db.execute(
        "INSERT INTO token_flag (mint, flag, first_seen_at, last_seen_at) VALUES (?,?,?,?)",
        (mint, "series_mismatch", LAUNCH_TS, LAUNCH_TS),
    )

    db.execute("DELETE FROM token WHERE mint = ?", (mint,))

    for table in ("pool", "metric", "metric_component", "token_flag"):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table


def test_candles_are_not_cascade_deleted(db: sqlite3.Connection) -> None:
    """``candle.subject`` is polymorphic (mint or pool address), so it cannot be a foreign key.

    The data model therefore leaves candle rows in place when a token disappears; removing them
    is an explicit step for the owner of the delete, and invariant I7 flags the leftovers.
    """
    add_run(db)
    mint, _ = add_token_with_pool(db)
    add_candle(db, series_scope="token", subject=mint)

    db.execute("DELETE FROM token WHERE mint = ?", (mint,))

    assert db.execute("SELECT count(*) FROM candle").fetchone()[0] == 1
    assert "I7" in _codes(db)


def test_deleting_a_metric_removes_its_components(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db)
    add_component(db)
    db.execute("DELETE FROM metric WHERE mint = ?", (MINT,))
    assert db.execute("SELECT count(*) FROM metric_component").fetchone()[0] == 0


def test_candle_scope_decides_which_parent_it_belongs_to(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, pool = add_token_with_pool(db)
    add_candle(db, series_scope="token", subject=mint)
    add_candle(db, series_scope="pool", subject=pool, bucket_ts=LAUNCH_HOUR + HOUR)
    assert db.execute("SELECT count(*) FROM candle").fetchone()[0] == 2
    assert _codes(db) == []


# --- canonical pool consistency (I4, I5) ------------------------------------


def test_resolved_token_with_earliest_canonical_pool_is_consistent(seeded: sqlite3.Connection) -> None:
    assert check_invariants(seeded) == []


def test_discovered_token_without_a_canonical_pool_is_allowed(db: sqlite3.Connection) -> None:
    add_token(db, MINT, state="DISCOVERED", canonical_pool=None, confidence=None)
    assert _codes(db) == []


def test_two_canonical_pools_for_one_mint_is_a_violation(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR)
    add_pool(db, POOL_B, created_ts=LAUNCH_HOUR + HOUR, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))
    violations = check_invariants(db)
    assert [v.code for v in violations].count("I4") >= 1
    assert any("2 canonical pools" in v.detail for v in violations)


def test_canonical_pool_must_be_the_earliest_created(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR, relation="sibling")
    add_pool(db, POOL_B, created_ts=LAUNCH_HOUR + HOUR, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL_B, MINT))
    violations = check_invariants(db)
    assert any(v.code == "I4" and "earliest" in v.detail for v in violations)


def test_ties_on_creation_time_accept_either_tied_pool(db: sqlite3.Connection) -> None:
    """A created_ts tie is decided by 24h volume, which the schema does not store.

    So the invariant can only prove "one of the earliest pools is canonical"; both orders below
    must be consistent, and a canonical pool with a *later* timestamp must not be.
    """
    add_token(db)
    first, second = sorted([POOL, POOL_B])
    add_pool(db, first, created_ts=LAUNCH_HOUR, relation="canonical")
    add_pool(db, second, created_ts=LAUNCH_HOUR, relation="sibling")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (first, MINT))
    assert check_invariants(db) == []

    # The volume tie-break may legitimately pick the larger address.
    db.execute("UPDATE pool SET relation = 'sibling' WHERE address = ?", (first,))
    db.execute("UPDATE pool SET relation = 'canonical' WHERE address = ?", (second,))
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (second, MINT))
    assert check_invariants(db) == []


def test_canonical_pool_with_a_later_timestamp_is_a_violation(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR, relation="sibling")
    add_pool(db, POOL_B, created_ts=LAUNCH_HOUR + HOUR, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL_B, MINT))
    assert "I4" in _codes(db)


def test_canonical_pool_must_exist(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR)
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL_C, MINT))
    assert "I5" in _codes(db)


def test_canonical_pool_must_belong_to_the_token(db: sqlite3.Connection) -> None:
    add_token(db, MINT)
    add_token(db, MINT_B)
    add_pool(db, POOL, mint=MINT, created_ts=LAUNCH_HOUR)
    add_pool(db, POOL_B, mint=MINT_B, created_ts=LAUNCH_HOUR)
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL_B, MINT))
    violations = check_invariants(db)
    assert any(v.code == "I5" and "belongs to" in v.detail for v in violations)


def test_referenced_pool_must_be_marked_canonical(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR, relation="sibling")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))
    violations = check_invariants(db)
    assert any(v.code == "I5" and "relation sibling" in v.detail for v in violations)


def test_canonical_pool_must_be_referenced_by_its_token(db: sqlite3.Connection) -> None:
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR, relation="canonical")
    add_pool(db, POOL_B, created_ts=LAUNCH_HOUR + HOUR, relation="canonical")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (POOL, MINT))
    violations = check_invariants(db)
    assert any(v.code == "I5" and "does not reference" in v.detail for v in violations)


# --- data-level invariants ---------------------------------------------------


def test_candle_subject_must_resolve_per_scope(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token(db)
    add_pool(db, POOL, created_ts=LAUNCH_HOUR)
    add_candle(db, series_scope="token", subject=POOL)  # a pool address where a mint is required
    violations = check_invariants(db)
    assert any(v.code == "I7" for v in violations)


def test_pool_scoped_candle_for_unknown_pool_is_a_violation(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token(db)
    add_candle(db, series_scope="pool", subject=POOL_C)
    assert "I7" in _codes(db)


def test_cohort_quartiles_require_computed_status(db: sqlite3.Connection) -> None:
    db.execute(
        "INSERT INTO cohort_cell (cell_key, horizon, launch_day, dex, quote_class, level,"
        " n_peers, n_computed, status, p50, computed_at)"
        " VALUES ('1h|2026-12-04|pumpswap|SOL','1h','2026-12-04','pumpswap','SOL','EXACT',6,6,"
        "'INSUFFICIENT_SAMPLE',0.35,?)",
        (LAUNCH_TS,),
    )
    violations = check_invariants(db)
    assert any(v.code == "I8" for v in violations)


def test_cohort_cell_below_threshold_has_no_quartiles(seeded: sqlite3.Connection) -> None:
    seeded.execute(
        "INSERT INTO cohort_cell (cell_key, horizon, launch_day, dex, quote_class, level,"
        " n_peers, n_computed, status, computed_at)"
        " VALUES ('1h|2026-12-04|pumpswap|SOL','1h','2026-12-04','pumpswap','SOL','EXACT',6,6,"
        "'INSUFFICIENT_SAMPLE',?)",
        (LAUNCH_TS,),
    )
    assert check_invariants(seeded) == []


def test_computed_inactivity_requires_window_counts(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="inactivity_24h", horizon="", value=0.4583, series_scope="pool")
    violations = check_invariants(db)
    assert any(v.code == "I9" for v in violations)


def test_computed_inactivity_with_counts_is_consistent(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="inactivity_24h", horizon="", value=0.4583, series_scope="pool")
    add_component(db, metric="inactivity_24h", horizon="", name="observed_buckets", value=24)
    add_component(db, metric="inactivity_24h", horizon="", name="expected_buckets", value=24)
    assert check_invariants(db) == []


def test_excluded_token_must_not_have_computed_metrics(db: sqlite3.Connection) -> None:
    add_token(db, state="EXCLUDED")
    add_metric(db)
    violations = check_invariants(db)
    assert any(v.code == "I1" for v in violations)


def test_invariant_report_is_empty_for_a_realistic_token(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, pool = add_token_with_pool(db)
    add_metric(db, horizon="1h", value=0.41)
    add_metric(db, horizon="24h", status="NOT_YET_ELAPSED")
    add_metric(db, metric="volume_decay", horizon="", status="NOT_YET_ELAPSED", series_scope="pool")
    add_candle(db, series_scope="token", subject=mint)
    add_candle(db, series_scope="pool", subject=pool, bucket_ts=LAUNCH_HOUR + HOUR)
    assert check_invariants(db) == []
