"""Pytest fixtures for the M0 schema suite.

Every fixture opens a real SQLite database and runs the real migrator; nothing is stubbed,
so the tests exercise the same pragmas and DDL the application will use.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.db.connect import connect
from backend.db.migrations import migrate

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def db() -> sqlite3.Connection:
    """A migrated in-memory database."""
    conn = connect(":memory:")
    migrate(conn)
    yield conn
    conn.close()


@pytest.fixture
def empty_db() -> sqlite3.Connection:
    """An un-migrated in-memory database (for migration tests)."""
    conn = connect(":memory:")
    yield conn
    conn.close()


@pytest.fixture
def file_db(tmp_path: Path) -> sqlite3.Connection:
    """A migrated file-backed database, so WAL can be observed."""
    conn = connect(tmp_path / "rigzy.db")
    migrate(conn)
    yield conn
    conn.close()


@pytest.fixture
def thread_db() -> sqlite3.Connection:
    """A migrated in-memory database whose connection may be used from several threads."""
    conn = connect(":memory:", check_same_thread=False)
    migrate(conn)
    yield conn
    conn.close()


@pytest.fixture
def seeded(db: sqlite3.Connection) -> sqlite3.Connection:
    """A resolved token with one canonical pool and a 1h price change."""
    from backend.tests.helpers import add_component, add_metric, add_run, add_token_with_pool

    add_run(db)
    add_token_with_pool(db)
    add_metric(db)
    add_component(db)
    return db
