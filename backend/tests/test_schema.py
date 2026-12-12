"""Schema initialization and structural equivalence with the approved data model."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

TABLES = {
    "schema_migration",
    "ingest_run",
    "token",
    "pool",
    "candle",
    "metric",
    "metric_component",
    "token_flag",
    "cohort_cell",
    "cohort_snapshot",
    "http_cache",
    "api_request",
    "pool_flow_snapshot",
    "pool_reserve",
}

INDEXES = {
    "idx_token_launch_day",
    "idx_token_observe",
    "idx_token_latest",
    "idx_pool_mint_created",
    "idx_pool_relation",
    "idx_candle_lookup",
    "idx_metric_status",
    "idx_cohort_lookup",
    "idx_cohort_snapshot_lookup",
    "idx_cache_expiry",
    "idx_api_request_time",
    "idx_api_request_status",
    "idx_pool_flow_lookup",
    "idx_pool_reserve_lookup",
}

VIEWS = {"v_launch_summary", "v_volume", "v_api_budget"}


def _names(conn: sqlite3.Connection, kind: str) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'", (kind,)
    ).fetchall()
    return {r[0] for r in rows}


def _load_validator():
    """Import the existing schema validator so the tests reuse its document parsing."""
    path = PROJECT_ROOT / "scripts" / "phase2_validate_schema.py"
    spec = importlib.util.spec_from_file_location("phase2_validate_schema", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fresh_database_creates_every_documented_table(db: sqlite3.Connection) -> None:
    assert _names(db, "table") == TABLES


def test_fresh_database_creates_every_documented_index(db: sqlite3.Connection) -> None:
    assert _names(db, "index") == INDEXES


def test_fresh_database_creates_every_documented_view(db: sqlite3.Connection) -> None:
    assert _names(db, "view") == VIEWS


def test_schema_matches_research_data_model(db: sqlite3.Connection) -> None:
    """No table, index or view may drift from the approved DDL in any line that matters.

    This is the guard against silently weakening a CHECK constraint: the comparison is on the
    normalized CREATE statement, so a dropped or loosened constraint fails the test.
    """
    validator = _load_validator()
    reference = validator.build_reference_db(PROJECT_ROOT / "research" / "PHASE_2_DATA_MODEL.md")
    try:
        expected = validator.object_sql(reference)
        actual = validator.object_sql(db)

        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        assert not missing, f"objects in the data model but not the schema: {missing}"
        assert not extra, f"objects in the schema but not the data model: {extra}"

        differing = [
            key for key in expected if expected[key] != actual[key]
        ]
        details = "\n\n".join(
            f"{kind} {name}\n  model : {expected[(kind, name)]}\n  schema: {actual[(kind, name)]}"
            for kind, name in differing
        )
        assert not differing, f"schema differs from the data model:\n{details}"
    finally:
        reference.close()


def test_foreign_keys_are_enabled(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_wal_is_enabled_for_file_databases(file_db: sqlite3.Connection) -> None:
    assert str(file_db.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"


def test_synchronous_is_normal(file_db: sqlite3.Connection) -> None:
    # 0=OFF, 1=NORMAL, 2=FULL, 3=EXTRA
    assert file_db.execute("PRAGMA synchronous").fetchone()[0] == 1


def test_busy_timeout_is_set(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_schema_version_matches_the_migration_ledger(db: sqlite3.Connection) -> None:
    latest = db.execute("SELECT max(version) FROM schema_migration").fetchone()[0]
    names = dict(db.execute("SELECT version, name FROM schema_migration").fetchall())
    assert names == {
        1: "initial_schema",
        2: "cohort_snapshot",
        3: "candle_metrics",
        4: "forward_observations",
    }
    assert latest == 4
    assert db.execute("PRAGMA user_version").fetchone()[0] == latest


def test_ledger_table_is_part_of_the_schema(db: sqlite3.Connection) -> None:
    columns = [r[1] for r in db.execute("PRAGMA table_info(schema_migration)")]
    assert columns == ["version", "name", "applied_at"]
