"""Connection factory: the one place pragmas are set."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.config import PRAGMAS


class ConnectionError_(RuntimeError):
    """Raised when the database cannot be configured as required."""


def connect(
    path: str | Path, *, create_parents: bool = True, check_same_thread: bool = True
) -> sqlite3.Connection:
    """Open ``path`` with the schema's required pragmas applied.

    ``path`` may be ``":memory:"`` (tests); WAL is not available there and the
    returned journal mode will be ``"memory"``, which is expected.

    ``check_same_thread=False`` is for the source client, whose worker threads share one
    connection; every write there is serialized by the client's own lock.
    """
    target = str(path)
    if target != ":memory:" and create_parents:
        Path(target).parent.mkdir(parents=True, exist_ok=True)

    # isolation_level=None -> autocommit; the migration runner manages transactions
    # explicitly with BEGIN IMMEDIATE so a failed migration cannot leave half a schema.
    conn = sqlite3.connect(
        target, isolation_level=None, timeout=5.0, check_same_thread=check_same_thread
    )
    conn.row_factory = sqlite3.Row

    for pragma, value in PRAGMAS:
        conn.execute(f"PRAGMA {pragma} = {value}")

    # Verify the setting that silently disables every FK/CASCADE in the schema.
    enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    if enabled != 1:
        conn.close()
        raise ConnectionError_(f"foreign_keys could not be enabled on {target}")

    return conn


def journal_mode(conn: sqlite3.Connection) -> str:
    """Return the active journal mode (``wal`` for file databases)."""
    return str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
