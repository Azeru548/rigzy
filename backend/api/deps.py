"""Shared request dependencies: one read-only database connection per request."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request

from backend.api.errors import ApiError
from backend.db.connect import ConnectionError_, connect

#: Single-flight lock per mint for on-demand resolution, shared by every request in this
#: process. Two simultaneous lookups of the same unknown mint collapse into one resolve +
#: observe +
#: snapshot pass instead of racing writes into the ingest jobs.
_resolve_locks: dict[str, threading.Lock] = {}
_resolve_locks_guard = threading.Lock()


def mint_lock(mint: str) -> threading.Lock:
    """Return the shared per-mint lock (created on first use)."""
    with _resolve_locks_guard:
        lock = _resolve_locks.get(mint)
        if lock is None:
            lock = threading.Lock()
            _resolve_locks[mint] = lock
        return lock


def open_db(request: Request) -> Iterator[None]:
    """Attach a query-only connection to ``request.state.db`` for the life of the request.

    ``PRAGMA query_only = ON`` makes the read-only contract a property of the connection: a route
    that tried to write would fail instead of quietly mutating the database the jobs own.
    """
    path = Path(request.app.state.db_path)
    if not path.exists():
        raise ApiError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message="The Rigzy database is not available on this server.",
        )
    try:
        # P11: Starlette runs a sync dependency, the endpoint and its cleanup on threadpool
        # threads it picks independently, so the same request can open the connection on one
        # thread and read or close it on another. That raised "SQLite objects created in a
        # thread can only be used in that same thread" under parallel page loads and returned
        # 500 for a request that is perfectly valid. One connection serves exactly one request,
        # one statement at a time, so it is never used concurrently and the thread check only
        # gets in the way.
        conn = connect(path, check_same_thread=False)
    except (ConnectionError_, sqlite3.Error) as exc:
        raise ApiError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message=f"The Rigzy database could not be opened: {exc}",
        ) from exc

    conn.execute("PRAGMA query_only = ON")
    request.state.db = conn
    try:
        yield
    finally:
        conn.close()


def database_path(request: Request) -> Path:
    """The configured database path, or 503 when the file is missing."""
    path = Path(request.app.state.db_path)
    if not path.exists():
        raise ApiError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message="The Rigzy database is not available on this server.",
        )
    return path


def open_write_db(request: Request) -> Iterator[sqlite3.Connection]:
    """A writable connection for on-demand resolution, closed after the request.

    The read routes keep their ``query_only`` connection; this one exists only for the
    resolve endpoint. ``check_same_thread=False`` for the same Starlette threadpool
    reason as in :func:`open_db`, and ``busy_timeout`` (set by ``connect``) makes the
    write wait out a scheduler transaction instead of failing with "database is locked".
    """
    path = database_path(request)
    try:
        conn = connect(path, check_same_thread=False)
    except (ConnectionError_, sqlite3.Error) as exc:
        raise ApiError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message=f"The Rigzy database could not be opened: {exc}",
        ) from exc
    try:
        yield conn
    finally:
        conn.close()
