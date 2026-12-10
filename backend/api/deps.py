"""Shared request dependencies: one read-only database connection per request."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request

from backend.api.errors import ApiError
from backend.db.connect import ConnectionError_, connect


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
        conn = connect(path)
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
