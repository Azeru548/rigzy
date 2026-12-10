"""Verified SQLite backup for the Rigzy volume.

`cp rigzy.db backup.db` is not a backup: in WAL mode it can miss committed pages, and it copies
whatever torn state the writer is in. This script uses the SQLite online backup API, so the copy is
transactionally consistent while jobs keep writing, and then it proves the copy with
`PRAGMA integrity_check` before it replaces the target file.

The backup keeps the source's `user_version`, so a restore can be checked against the migrations
this code knows about.

CLI::

    python scripts/backup_db.py                          # var/rigzy.db -> var/backups/
    python scripts/backup_db.py --db /data/rigzy.db --out /data/backups --keep 7
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # allow `python scripts/backup_db.py`
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import db_path  # noqa: E402


class BackupError(RuntimeError):
    """The backup could not be produced or did not verify."""


def backup_database(source: sqlite3.Connection, target: Path) -> Path:
    """Write a consistent copy of ``source`` to ``target`` and verify it.

    The copy is written to a temporary name and renamed, so a reader never sees a half file and a
    failed backup never replaces a good one.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".partial")
    if temporary.exists():
        temporary.unlink()

    destination = sqlite3.connect(str(temporary))
    try:
        source.backup(destination)
        verdict = destination.execute("PRAGMA integrity_check").fetchone()[0]
        if verdict != "ok":
            raise BackupError(f"backup failed its integrity check: {verdict}")
        version = destination.execute("PRAGMA user_version").fetchone()[0]
    finally:
        destination.close()

    os.replace(temporary, target)
    if int(version) < 1:
        raise BackupError("backup has no schema version; the source is not a migrated database")
    return target


def prune_backups(directory: Path, *, keep: int) -> list[Path]:
    """Delete the oldest backups beyond ``keep``. Returns the removed paths."""
    files = sorted(Path(directory).glob("rigzy-*.db"), key=lambda item: item.name)
    removed: list[Path] = []
    for item in files[: max(0, len(files) - keep)]:
        try:
            item.unlink()
            removed.append(item)
        except OSError:
            continue
    return removed


def daily_name(now: int | None = None) -> str:
    stamp = datetime.fromtimestamp(
        int(now if now is not None else datetime.now(timezone.utc).timestamp()), timezone.utc
    )
    return f"rigzy-{stamp.strftime('%Y%m%d')}.db"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a verified SQLite backup.")
    parser.add_argument("--db", default=None, help="source database (default: DB_PATH)")
    parser.add_argument("--out", default=None, help="backup directory (default: var/backups)")
    parser.add_argument("--keep", type=int, default=7, help="backups to keep (default: 7)")
    parser.add_argument("--name", default=None, help="file name (default: rigzy-YYYYMMDD.db)")
    args = parser.parse_args(argv)

    source = Path(args.db) if args.db else db_path()
    if not source.exists():
        print(f"backup: source database not found: {source}", file=sys.stderr)
        return 1
    directory = Path(args.out) if args.out else Path("var") / "backups"

    conn = sqlite3.connect(str(source))
    try:
        target = backup_database(conn, directory / (args.name or daily_name()))
    except (sqlite3.Error, BackupError, OSError) as exc:
        print(f"backup: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    removed = prune_backups(directory, keep=args.keep)
    size_mb = round(target.stat().st_size / (1024 * 1024), 2)
    print(f"backup written: {target} ({size_mb} MB, verified)")
    if removed:
        print(f"pruned: {', '.join(item.name for item in removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
