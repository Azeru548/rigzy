"""Migration behaviour: version tracking, idempotency, refusal of unsafe databases."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.db import migrations as migrations_mod
from backend.db.migrate import init_db
from backend.db.migrations import (
    Migration,
    MigrationError,
    applied_versions,
    load_migrations,
    migrate,
    pending_versions,
    schema_version,
    split_statements,
    user_version,
)
from backend.tests.helpers import (
    LAUNCH_TS,
    add_component,
    add_metric,
    add_run,
    add_token_with_pool,
)


def _bad_migration(version: int = 2) -> Migration:
    return Migration(version, "broken", "CREATE TABLE will_fail (a INTEGER);\nSELECT nope FROM nowhere;\n")


def test_migrate_applies_every_known_migration(empty_db: sqlite3.Connection) -> None:
    applied = migrate(empty_db)
    assert applied == [m.version for m in load_migrations()]


def test_second_run_applies_nothing(empty_db: sqlite3.Connection) -> None:
    migrate(empty_db)
    assert migrate(empty_db) == []
    assert schema_version(empty_db) == max(m.version for m in load_migrations())


def test_pending_is_empty_after_migrating(empty_db: sqlite3.Connection) -> None:
    assert [m.version for m in pending_versions(empty_db)] == [m.version for m in load_migrations()]
    migrate(empty_db)
    assert pending_versions(empty_db) == []


def test_ledger_records_name_and_timestamp(empty_db: sqlite3.Connection) -> None:
    migrate(empty_db)
    row = empty_db.execute(
        "SELECT version, name, applied_at FROM schema_migration ORDER BY version"
    ).fetchone()
    assert (row["version"], row["name"]) == (1, "initial_schema")
    assert isinstance(row["applied_at"], int) and row["applied_at"] > 0
    assert applied_versions(empty_db) == {
        1: "initial_schema",
        2: "cohort_snapshot",
        3: "candle_metrics",
        4: "forward_observations",
    }


def test_user_version_tracks_the_ledger(empty_db: sqlite3.Connection) -> None:
    migrate(empty_db)
    assert user_version(empty_db) == schema_version(empty_db) == 4


def test_repeated_initialization_is_idempotent(file_db: sqlite3.Connection, tmp_path: Path) -> None:
    """Re-initializing an existing database must not re-apply, duplicate or lose anything."""
    add_run(file_db)
    add_token_with_pool(file_db)
    before_objects = file_db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]

    file_db.close()
    again = init_db(tmp_path / "rigzy.db")
    try:
        assert schema_version(again) == 4
        assert again.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == before_objects
        assert again.execute("SELECT count(*) FROM schema_migration").fetchone()[0] == 4
        assert again.execute("SELECT count(*) FROM token").fetchone()[0] == 1
        assert migrate(again) == []
    finally:
        again.close()


def test_failed_migration_rolls_back_completely(empty_db: sqlite3.Connection, monkeypatch) -> None:
    monkeypatch.setattr(
        migrations_mod, "load_migrations", lambda: (load_migrations()[0], _bad_migration())
    )
    with pytest.raises(MigrationError) as excinfo:
        migrate(empty_db)
    assert "migration 2" in str(excinfo.value)

    # migration 1 was committed; migration 2 left nothing behind
    assert schema_version(empty_db) == 1
    assert empty_db.execute("PRAGMA user_version").fetchone()[0] == 1
    assert empty_db.execute(
        "SELECT count(*) FROM sqlite_master WHERE name = 'will_fail'"
    ).fetchone()[0] == 0


def test_refuses_a_database_newer_than_the_code(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO schema_migration (version, name, applied_at) VALUES (99, 'future', 0)")
    with pytest.raises(MigrationError, match="newer schema"):
        migrate(db)


def test_refuses_a_database_without_a_ledger(empty_db: sqlite3.Connection) -> None:
    empty_db.execute("CREATE TABLE foreign_table (a INTEGER)")
    with pytest.raises(MigrationError, match="no migration ledger"):
        migrate(empty_db)


def test_refuses_a_renamed_applied_migration(db: sqlite3.Connection, monkeypatch) -> None:
    db.execute("UPDATE schema_migration SET name = 'renamed' WHERE version = 1")
    with pytest.raises(MigrationError, match="modified after being applied"):
        migrate(db)


def test_detects_gaps_in_the_ledger(db: sqlite3.Connection, monkeypatch) -> None:
    known = load_migrations()
    fifth = Migration(5, "extra_table", "CREATE TABLE extra (a INTEGER);")
    monkeypatch.setattr(migrations_mod, "load_migrations", lambda: (*known, fifth))
    migrate(db)
    assert schema_version(db) == 5

    db.execute("DELETE FROM schema_migration WHERE version = 1")
    with pytest.raises(MigrationError, match="gaps"):
        schema_version(db)


def test_migration_3_preserves_rows_and_widens_only_the_enumerations(
    empty_db: sqlite3.Connection, monkeypatch
) -> None:
    """The P1 rebuild must keep every verdict and component, and add no new rule."""
    known = load_migrations()
    monkeypatch.setattr(migrations_mod, "load_migrations", lambda: known[:2])
    migrate(empty_db)
    assert schema_version(empty_db) == 2

    add_run(empty_db)
    add_token_with_pool(empty_db)
    add_metric(empty_db, value=0.41)
    add_component(empty_db, name="entry", value=1e-6)
    add_component(empty_db, name="observed_buckets", value=24.0)

    monkeypatch.setattr(migrations_mod, "load_migrations", lambda: known[:3])
    assert migrate(empty_db) == [3]

    metric = empty_db.execute(
        "SELECT status, value, bucket_ts FROM metric WHERE metric = 'price_change'"
    ).fetchone()
    assert tuple(metric) == ("COMPUTED", 0.41, metric[2])
    assert empty_db.execute("SELECT count(*) FROM metric_component").fetchone()[0] == 2

    # The views survive the rebuild and still serve the launch summary.
    row = empty_db.execute("SELECT s_1h, v_1h FROM v_launch_summary").fetchone()
    assert tuple(row) == ("COMPUTED", 0.41)

    # The new names are accepted; the old rules still reject anything outside the lists.
    empty_db.execute(
        "INSERT INTO metric (mint, metric, horizon, status, value, bucket_ts, computed_at)"
        " SELECT mint, 'max_drawdown', '', 'COMPUTED', -0.5, ?, ? FROM token"
        " LIMIT 1",
        (LAUNCH_TS, LAUNCH_TS),
    )
    empty_db.execute(
        "INSERT INTO metric_component (mint, metric, horizon, name, value)"
        " SELECT mint, 'max_drawdown', '', 'peak', 2.0 FROM metric"
        " WHERE metric = 'max_drawdown'"
    )
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        empty_db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, computed_at)"
            " SELECT mint, 'liquidity_retention', '', 'UNAVAILABLE', ? FROM token LIMIT 1",
            (LAUNCH_TS,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        empty_db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, computed_at)"
            " SELECT mint, 'volatility', '1h', 'UNAVAILABLE', ? FROM token LIMIT 1",
            (LAUNCH_TS,),
        )

    # The component foreign key still cascades from the metric row.
    empty_db.execute("DELETE FROM metric WHERE metric = 'max_drawdown'")
    assert (
        empty_db.execute(
            "SELECT count(*) FROM metric_component WHERE metric = 'max_drawdown'"
        ).fetchone()[0]
        == 0
    )


def test_migration_3_leaves_the_schema_matching_the_data_model(db: sqlite3.Connection) -> None:
    """A renamed table would carry quoted SQL and break the line-for-line comparison."""
    sql = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'metric'"
    ).fetchone()[0]
    assert '"metric"' not in sql
    assert "intraday_range" in sql and "time_to_peak" in sql


def test_split_statements_handles_semicolons_inside_literals() -> None:
    statements = split_statements(
        "CREATE TABLE t (a TEXT DEFAULT 'x;y');\n"
        "CREATE VIEW v AS SELECT strftime('%Y-%m-%d', 0, 'unixepoch') AS d;\n"
    )
    assert len(statements) == 2
    assert "x;y" in statements[0]
    assert statements[1].startswith("CREATE VIEW")


def test_split_statements_drops_comments() -> None:
    statements = split_statements("-- a comment\nCREATE TABLE t (a INTEGER);\n-- trailing\n")
    assert statements == ["CREATE TABLE t (a INTEGER);"]


def test_split_statements_rejects_unterminated_sql() -> None:
    with pytest.raises(MigrationError, match="unterminated"):
        split_statements("CREATE TABLE t (a INTEGER)")
