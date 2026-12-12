"""Versioned migration runner.

Rules
-----
* Migrations are ordered, immutable ``Migration`` records held in ``load_migrations()``.
* Each migration runs inside a single ``BEGIN IMMEDIATE`` transaction, so a failure
  leaves the database exactly as it was (SQLite DDL is transactional).
* Applied versions are recorded in ``schema_migration`` with the migration's name;
  ``PRAGMA user_version`` mirrors the highest applied version for a cheap external check.
* Running the migrator again applies nothing (idempotent by version, not by text).
* A database that is *newer* than this code, or whose applied names do not match,
  is refused rather than modified.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA_DIR = Path(__file__).parent

#: Migration ledger table; created by migration 1, so it may not exist yet.
LEDGER_TABLE = "schema_migration"


class MigrationError(RuntimeError):
    """A migration could not be applied, or the ledger is inconsistent."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def load_migrations() -> tuple[Migration, ...]:
    """Return every known migration in ascending version order.

    ``schema.sql`` is migration 1. Future migrations are appended here with the next
    version number and their own SQL file; existing files are never edited.
    """
    migrations = (
        Migration(1, "initial_schema", (SCHEMA_DIR / "schema.sql").read_text(encoding="utf-8")),
        Migration(
            2,
            "cohort_snapshot",
            (SCHEMA_DIR / "migration_0002_cohort_snapshot.sql").read_text(encoding="utf-8"),
        ),
        Migration(
            3,
            "candle_metrics",
            (SCHEMA_DIR / "migration_0003_candle_metrics.sql").read_text(encoding="utf-8"),
        ),
        Migration(
            4,
            "forward_observations",
            (SCHEMA_DIR / "migration_0004_forward_observations.sql").read_text(encoding="utf-8"),
        ),
    )
    versions = [m.version for m in migrations]
    if versions != sorted(set(versions)):
        raise MigrationError(f"migration versions must be unique and ordered, got {versions}")
    return migrations


def split_statements(sql: str) -> list[str]:
    """Split a SQL script into complete statements.

    Uses ``sqlite3.complete_statement`` so semicolons inside string literals
    (``'%Y-%m-%d'``, JSON defaults) and multi-line views are handled correctly.
    Comments and blank fragments are dropped.
    """
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    tail = buffer.strip()
    if tail and not all(
        part.strip() == "" or part.strip().startswith("--") for part in tail.splitlines()
    ):
        raise MigrationError(f"migration has an unterminated statement: {tail[:120]!r}")
    cleaned = []
    for statement in statements:
        body = "\n".join(
            line for line in statement.splitlines() if not line.strip().startswith("--")
        ).strip()
        if body:
            cleaned.append(body)
    return cleaned


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _object_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name <> ?",
        (LEDGER_TABLE,),
    )
    return {r[0] for r in rows}


def applied_versions(conn: sqlite3.Connection) -> dict[int, str]:
    """Return ``{version: name}`` from the ledger (empty if the ledger is absent)."""
    if not _table_exists(conn, LEDGER_TABLE):
        return {}
    rows = conn.execute(f"SELECT version, name FROM {LEDGER_TABLE} ORDER BY version")
    return {int(r["version"]): str(r["name"]) for r in rows}


def pending_versions(conn: sqlite3.Connection) -> list[Migration]:
    """Migrations known to this code but not yet applied."""
    applied = applied_versions(conn)
    return [m for m in load_migrations() if m.version not in applied]


def _current_version(conn: sqlite3.Connection, applied: dict[int, str]) -> int:
    if not applied:
        return 0
    version = max(applied)
    missing = sorted(set(range(1, version + 1)) - set(applied))
    if missing:
        raise MigrationError(f"migration ledger has gaps at version(s) {missing}")
    return version


def _preflight(conn: sqlite3.Connection, applied: dict[int, str], known: tuple[Migration, ...]) -> None:
    current = max(applied) if applied else 0
    target = max(m.version for m in known)

    if current > target:
        raise MigrationError(
            f"database is at version {current}, this code only knows up to {target}; "
            "refusing to touch a newer schema"
        )

    # Only a database we are willing to migrate needs a gap-free ledger.
    if applied:
        _current_version(conn, applied)

    by_version = {m.version: m for m in known}
    for version, name in applied.items():
        if by_version[version].name != name:
            raise MigrationError(
                f"migration {version} is recorded as {name!r} but this code calls it "
                f"{by_version[version].name!r}; the migration file was modified after being applied"
            )

    if not applied and _object_names(conn):
        names = sorted(_object_names(conn))
        raise MigrationError(
            "database already contains tables but has no migration ledger "
            f"({', '.join(names[:5])}...); it was not created by this migrator. "
            "Use a fresh path or delete the file."
        )


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply every pending migration. Returns the versions applied by this call."""
    known = load_migrations()
    applied = applied_versions(conn)
    _preflight(conn, applied, known)

    newly_applied: list[int] = []
    for migration in known:
        if migration.version in applied:
            continue

        statements = split_statements(migration.sql)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                f"INSERT INTO {LEDGER_TABLE} (version, name, applied_at) VALUES (?, ?, ?)",
                (migration.version, migration.name, int(time.time())),
            )
            conn.execute(f"PRAGMA user_version = {migration.version}")
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            conn.execute("ROLLBACK")
            raise MigrationError(
                f"migration {migration.version} ({migration.name}) failed: {exc}"
            ) from exc
        newly_applied.append(migration.version)

    return newly_applied


def schema_version(conn: sqlite3.Connection) -> int:
    """Highest applied migration version, read from the ledger."""
    return _current_version(conn, applied_versions(conn))


def user_version(conn: sqlite3.Connection) -> int:
    """``PRAGMA user_version``, which mirrors :func:`schema_version`."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])
