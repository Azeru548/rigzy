"""Restore a Rigzy backup onto the persistent volume.

Safety rules:

* the backup is verified (`PRAGMA integrity_check`) before anything else happens;
* an existing target is only replaced with ``--force``;
* `-wal` and `-shm` side files are removed, because a stale WAL beside a restored file would
  replay writes that belong to the old database;
* after the copy, the schema version of the restored file is printed so it can be compared with
  what the running code knows.

CLI::

    python scripts/restore_db.py --from var/backups/rigzy-20261210.db --db /data/rigzy.db --force
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from pathlib import Path


class RestoreError(RuntimeError):
    """The backup is unusable or the target cannot be replaced safely."""


def verify_backup(path: Path) -> int:
    """Return the backup's schema version, or raise if it is not a healthy database."""
    if not path.exists():
        raise RestoreError(f"backup not found: {path}")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        verdict = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if verdict != "ok":
            raise RestoreError(f"backup failed its integrity check: {verdict}")
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
    finally:
        conn.close()
    if version < 1 or tables < 1:
        raise RestoreError("backup has no schema; refusing to restore it")
    return version


def restore_database(backup: Path, target: Path, *, force: bool = False) -> int:
    version = verify_backup(backup)
    if target.exists() and not force:
        raise RestoreError(f"target exists: {target} (use --force to replace it)")

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".restoring")
    shutil.copyfile(backup, temporary)

    for side in (target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
        if side.exists():
            side.unlink()
    os.replace(temporary, target)
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore a Rigzy backup.")
    parser.add_argument("--from", dest="source", required=True, help="backup file to restore")
    parser.add_argument("--db", required=True, help="target database path")
    parser.add_argument("--force", action="store_true", help="replace an existing target")
    args = parser.parse_args(argv)

    try:
        version = restore_database(Path(args.source), Path(args.db), force=args.force)
    except (RestoreError, OSError) as exc:
        print(f"restore: {exc}", file=sys.stderr)
        return 1

    print(f"restored {args.source} -> {args.db} (schema version {version})")
    print("start the API and run `python -m backend.db.migrate --check` to confirm the invariants")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
