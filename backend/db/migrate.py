"""CLI: initialize, inspect and validate the Rigzy database.

    python -m backend.db.migrate                  # create/migrate var/rigzy.db
    python -m backend.db.migrate --db path/to.db  # explicit target
    python -m backend.db.migrate --check          # migrate, then verify invariants
    python -m backend.db.migrate --status         # show version/objects only, no writes
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from backend.config import db_path
from backend.db.connect import connect, journal_mode
from backend.db.invariants import check_invariants
from backend.db.migrations import (
    MigrationError,
    applied_versions,
    migrate,
    pending_versions,
    schema_version,
    user_version,
)


def init_db(path: str | Path) -> "object":
    """Open ``path``, apply all migrations, and return the connection.

    Safe to call on every process start: a migrated database applies nothing.
    """
    conn = connect(path)
    try:
        migrate(conn)
    except Exception:
        conn.close()
        raise
    return conn


def _report(conn, path: str, applied_now: list[int]) -> None:
    tables = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    views = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'view'"
    ).fetchone()[0]
    indexes = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    print(f"db            : {path}")
    print(f"journal_mode  : {journal_mode(conn)}")
    print(f"foreign_keys  : {conn.execute('PRAGMA foreign_keys').fetchone()[0]}")
    print(f"version       : {schema_version(conn)} (user_version {user_version(conn)})")
    print(f"applied now   : {applied_now or 'none'}")
    print(f"pending       : {[m.version for m in pending_versions(conn)] or 'none'}")
    print(f"objects       : {tables} tables, {indexes} indexes, {views} views")
    print(f"ledger        : {applied_versions(conn)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rigzy schema initializer (M0)")
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument("--check", action="store_true", help="verify schema invariants after migrating")
    parser.add_argument("--status", action="store_true", help="report state without migrating")
    args = parser.parse_args(argv)

    path = Path(args.db) if args.db else db_path()

    try:
        if args.status:
            conn = connect(path)
            _report(conn, str(path), [])
        else:
            conn = connect(path)
            applied_now = migrate(conn)
            _report(conn, str(path), applied_now)
    except MigrationError as exc:
        print(f"migration error: {exc}", file=sys.stderr)
        return 2

    if args.check:
        violations = check_invariants(conn)
        if violations:
            print(f"invariants    : {len(violations)} VIOLATION(S)")
            for violation in violations:
                print(f"  - {violation.code}: {violation.detail}")
            conn.close()
            return 1
        print("invariants    : ok")

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
