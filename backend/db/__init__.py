"""Database package: connection, migrations, invariants.

``init_db`` is re-exported lazily so that ``python -m backend.db.migrate`` does not import
the module it is about to execute (which triggers a runpy warning).
"""

from __future__ import annotations

from .connect import connect
from .invariants import InvariantViolation, check_invariants
from .migrations import (
    MigrationError,
    applied_versions,
    load_migrations,
    migrate,
    pending_versions,
)

__all__ = [
    "connect",
    "init_db",
    "migrate",
    "load_migrations",
    "applied_versions",
    "pending_versions",
    "MigrationError",
    "check_invariants",
    "InvariantViolation",
]


def __getattr__(name: str):
    if name == "init_db":
        from .migrate import init_db

        return init_db
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
