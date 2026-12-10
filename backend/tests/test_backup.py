"""Backup and restore: consistency, verification, side-file handling and refusal to clobber."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.tests.helpers import add_run, add_token_with_pool
from scripts.backup_db import BackupError, backup_database, prune_backups
from scripts.restore_db import RestoreError, restore_database, verify_backup


def _seed(conn: sqlite3.Connection, mint: str) -> None:
    add_run(conn, run_id=f"observe-{mint[-4:]}")
    add_token_with_pool(conn, mint=mint)


def test_a_backup_is_consistent_and_restorable(file_db: sqlite3.Connection, tmp_path: Path) -> None:
    _seed(file_db, "So11111111111111111111111111111111111111112")
    target = tmp_path / "backups" / "rigzy-20261210.db"

    written = backup_database(file_db, target)

    assert written == target and target.exists()
    assert not target.with_name(target.name + ".partial").exists()
    assert verify_backup(written) >= 1

    restored_path = tmp_path / "restored.db"
    restore_database(written, restored_path)
    restored = sqlite3.connect(str(restored_path))
    try:
        count = restored.execute("SELECT count(*) FROM token").fetchone()[0]
    finally:
        restored.close()
    assert count == 1


def test_a_broken_file_is_not_a_backup(tmp_path: Path) -> None:
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"this is not a database")
    with pytest.raises((RestoreError, sqlite3.DatabaseError)):
        verify_backup(broken)


def test_restore_refuses_to_replace_a_target_without_force(
    file_db: sqlite3.Connection, tmp_path: Path
) -> None:
    _seed(file_db, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")
    target = backup_database(file_db, tmp_path / "rigzy-20261210.db")
    existing = tmp_path / "restored" / "rigzy.db"
    existing.parent.mkdir()
    existing.write_bytes(b"do not lose me")

    with pytest.raises(RestoreError):
        restore_database(target, existing)
    assert existing.read_bytes() == b"do not lose me"

    restore_database(target, existing, force=True)
    assert existing.read_bytes() != b"do not lose me"


def test_restore_removes_stale_wal_side_files(
    file_db: sqlite3.Connection, tmp_path: Path
) -> None:
    _seed(file_db, "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")
    target = backup_database(file_db, tmp_path / "rigzy-20261210.db")
    destination = tmp_path / "restored" / "rigzy.db"
    destination.parent.mkdir()
    wal = destination.with_name(destination.name + "-wal")
    wal.write_bytes(b"stale wal")

    restore_database(target, destination)

    assert not wal.exists()


def test_prune_keeps_the_newest_backups(file_db: sqlite3.Connection, tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    for day in range(10, 15):
        backup_database(file_db, directory / f"rigzy-202612{day}.db")

    removed = prune_backups(directory, keep=3)

    assert [item.name for item in removed] == ["rigzy-20261210.db", "rigzy-20261211.db"]
    assert sorted(item.name for item in directory.glob("rigzy-*.db")) == [
        "rigzy-20261212.db",
        "rigzy-20261213.db",
        "rigzy-20261214.db",
    ]


def test_backup_fails_loudly_on_an_empty_source(tmp_path: Path) -> None:
    conn = sqlite3.connect(":memory:")  # no schema at all
    try:
        with pytest.raises(BackupError):
            backup_database(conn, tmp_path / "rigzy-empty.db")
    finally:
        conn.close()
