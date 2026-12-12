"""P2 — forward trading-flow and reserve observations.

Covers the parser (all fields, nulls, malformed values), dedupe of a repeated body, multiple
pools and DEXes, retention, the migration that adds the tables (and preserves existing rows),
backup/restore, the read API (computed and unavailable states), and one end-to-end regression
that a discovery page written from an already-fetched body also records its flow rows without
a single extra request.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.connect import connect
from backend.db.migrations import migrate, schema_version
from backend.jobs.discover import DiscoveryOptions, run_discovery
from backend.jobs.flow import (
    FLOW_WINDOWS,
    parse_flow,
    parse_reserve,
    prune_observations,
    record_observations,
)
from backend.sources.coingecko import Page
from backend.tests.helpers import (
    MINT,
    POOL,
    POOL_B,
    LAUNCH_TS,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)
from scripts.backup_db import backup_database
from scripts.restore_db import restore_database

NOW = int(datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc).timestamp())
SOL = "So11111111111111111111111111111111111111112"


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _item(
    *,
    address: str = POOL,
    mint: str = MINT,
    dex: str = "pumpswap",
    created_ts: int = NOW - 7200,
    reserve: object = "41230.5",
    transactions: bool = True,
    volume: bool = True,
    fdv: object = "1000000",
    market_cap: object = "800000",
    price: object = "0.000002",
) -> dict:
    attributes: dict = {
        "address": address,
        "pool_created_at": _iso(created_ts),
        "base_token_price_usd": price,
        "fdv_usd": fdv,
        "market_cap_usd": market_cap,
        "reserve_in_usd": reserve,
        "volume_usd": (
            {"m5": "10.5", "h1": "100.25", "h24": "1000.75"} if volume else {}
        ),
        "transactions": (
            {
                "m5": {"buys": 3, "sells": 1, "buyers": 2, "sellers": 1, "unique_traders": 2},
                "h24": {"buys": 30, "sells": 10, "buyers": 20, "sellers": 8,
                        "unique_traders": 25},
            }
            if transactions
            else {}
        ),
    }
    return {
        "id": f"solana_{address}",
        "type": "pool",
        "attributes": attributes,
        "relationships": {
            "base_token": {"data": {"id": f"solana_{mint}"}},
            "quote_token": {"data": {"id": f"solana_{SOL}"}},
            "dex": {"data": {"id": dex}},
        },
    }


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def test_parse_flow_reads_every_available_field() -> None:
    rows = parse_flow(_item(), observed_ts=NOW, source="new_pools")

    assert [row["window"] for row in rows] == ["m5", "h1", "h24"]
    h24 = next(row for row in rows if row["window"] == "h24")
    assert h24["buys"] == 30
    assert h24["sells"] == 10
    assert h24["buyers"] == 20
    assert h24["sellers"] == 8
    assert h24["unique_traders"] == 25
    assert h24["volume_usd"] == pytest.approx(1000.75)
    assert h24["fdv_usd"] == pytest.approx(1_000_000)
    assert h24["market_cap_usd"] == pytest.approx(800_000)
    assert h24["base_price_usd"] == pytest.approx(0.000002)
    assert h24["source"] == "new_pools"
    assert h24["observed_ts"] == NOW


def test_parse_flow_keeps_null_for_missing_windows_and_fields() -> None:
    rows = parse_flow(_item(transactions=False), observed_ts=NOW, source="megafilter")

    # Only the volume windows survive: no counter exists, so no count is invented as zero.
    assert [row["window"] for row in rows] == ["m5", "h1", "h24"]
    for row in rows:
        assert row["buys"] is None and row["sells"] is None
        assert row["buyers"] is None and row["sellers"] is None
        assert row["unique_traders"] is None
        assert row["volume_usd"] is not None


def test_parse_flow_returns_nothing_when_the_block_is_empty() -> None:
    assert parse_flow(_item(transactions=False, volume=False), observed_ts=NOW,
                      source="new_pools") == []


def test_parse_flow_rejects_malformed_and_negative_values() -> None:
    item = _item(fdv="not-a-number", market_cap=-5, price=True)
    item["attributes"]["transactions"]["h24"]["buys"] = "many"
    item["attributes"]["transactions"]["h24"]["sells"] = -3
    item["attributes"]["volume_usd"]["h24"] = "NaN"

    h24 = next(
        row
        for row in parse_flow(item, observed_ts=NOW, source="new_pools")
        if row["window"] == "h24"
    )
    assert h24["buys"] is None
    assert h24["sells"] is None
    assert h24["volume_usd"] is None
    assert h24["fdv_usd"] is None
    assert h24["market_cap_usd"] is None
    assert h24["base_price_usd"] is None


def test_parse_flow_ignores_non_object_items() -> None:
    assert parse_flow(None, observed_ts=NOW, source="new_pools") == []
    assert parse_flow({"attributes": None}, observed_ts=NOW, source="new_pools") == []


@pytest.mark.parametrize("value", [None, "", "abc", -1, float("inf")])
def test_parse_reserve_requires_a_usable_number(value: object) -> None:
    assert parse_reserve(_item(reserve=value), observed_ts=NOW, source="new_pools") is None


def test_parse_reserve_reads_the_value() -> None:
    row = parse_reserve(_item(reserve="41230.5"), observed_ts=NOW, source="token_pools")

    assert row == {
        "pool_address": POOL,
        "observed_ts": NOW,
        "reserve_usd": pytest.approx(41230.5),
        "source": "token_pools",
    }


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def _seed_pool(conn: sqlite3.Connection, *, pool: str = POOL, dex: str = "pumpswap") -> None:
    add_run(conn, run_id="observe-20261211T1200Z-aaaa1111")
    add_token(conn)
    add_pool(conn, pool, dex=dex)
    conn.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (pool, MINT))
    conn.commit()


def test_record_observations_writes_flow_and_reserve(db: sqlite3.Connection) -> None:
    _seed_pool(db)

    counts = record_observations(
        db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW + 1
    )

    assert counts == {
        "flow_inserted": 3,
        "reserve_inserted": 1,
        "skipped_no_pool": 0,
        "failed": False,
    }
    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 3
    reserve = db.execute("SELECT reserve_usd, source, retrieved_at FROM pool_reserve").fetchone()
    assert tuple(reserve) == (pytest.approx(41230.5), "new_pools", NOW + 1)


def test_repeated_processing_of_the_same_body_adds_no_row(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    first = record_observations(
        db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW
    )
    second = record_observations(
        db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW + 60
    )

    assert first["flow_inserted"] == 3
    assert second["flow_inserted"] == 0
    assert second["reserve_inserted"] == 0
    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 1


def test_a_new_observation_is_a_new_row(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    record_observations(db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW)
    record_observations(
        db, [_item(reserve="50000")], source="new_pools", observed_ts=NOW + 1800,
        retrieved_at=NOW + 1800,
    )

    assert db.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 2
    assert db.execute(
        "SELECT count(DISTINCT observed_ts) FROM pool_flow_snapshot"
    ).fetchone()[0] == 2


def test_unknown_pool_is_skipped_not_written(db: sqlite3.Connection) -> None:
    _seed_pool(db)

    counts = record_observations(
        db,
        [_item(address=POOL_B)],
        source="new_pools",
        observed_ts=NOW,
        retrieved_at=NOW,
    )

    assert counts["flow_inserted"] == 0
    assert counts["skipped_no_pool"] == 1
    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 0


def test_multiple_pools_and_dexes_keep_their_own_rows(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    add_token(db, "2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump")
    add_pool(
        db,
        POOL_B,
        mint="2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump",
        dex="raydium",
    )
    db.commit()

    counts = record_observations(
        db,
        [_item(), _item(address=POOL_B, mint="2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump",
                        dex="raydium")],
        source="trending_pools",
        observed_ts=NOW,
        retrieved_at=NOW,
    )

    assert counts["flow_inserted"] == 6
    assert counts["reserve_inserted"] == 2
    rows = db.execute(
        "SELECT p.dex, count(*) FROM pool_flow_snapshot f JOIN pool p ON p.address = f.pool_address"
        " GROUP BY p.dex ORDER BY p.dex"
    ).fetchall()
    assert [tuple(row) for row in rows] == [("pumpswap", 3), ("raydium", 3)]


def test_collection_failure_is_reported_and_does_not_raise(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    db.execute("DROP TABLE pool_reserve")

    counts = record_observations(
        db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW
    )

    assert counts["failed"] is True
    assert counts["flow_inserted"] == 0
    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 0


# --------------------------------------------------------------------------- #
# retention
# --------------------------------------------------------------------------- #
def test_prune_removes_only_observations_past_retention(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    old = NOW - 40 * 86400
    recent = NOW - 2 * 86400
    record_observations(db, [_item()], source="new_pools", observed_ts=old, retrieved_at=old)
    record_observations(db, [_item()], source="new_pools", observed_ts=recent,
                        retrieved_at=recent)

    removed = prune_observations(db, now=NOW, flow_days=30, reserve_days=365)

    assert removed == {"flow": 3, "reserve": 0}
    remaining = db.execute("SELECT DISTINCT observed_ts FROM pool_flow_snapshot").fetchall()
    assert [row[0] for row in remaining] == [recent]


def test_prune_applies_the_reserve_retention_separately(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    old = NOW - 400 * 86400
    record_observations(db, [_item()], source="new_pools", observed_ts=old, retrieved_at=old)

    removed = prune_observations(db, now=NOW, flow_days=30, reserve_days=365)

    assert removed == {"flow": 3, "reserve": 1}
    assert db.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 0


def test_prune_refuses_a_retention_shorter_than_a_day(db: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        prune_observations(db, now=NOW, flow_days=0, reserve_days=365)


# --------------------------------------------------------------------------- #
# migration and data preservation
# --------------------------------------------------------------------------- #
def _build_v3_database(path: Path) -> None:
    """A database at schema version 3 with real rows, as P1 left it."""
    conn = connect(path)
    try:
        for version, name, filename in (
            (1, "initial_schema", "schema.sql"),
            (2, "cohort_snapshot", "migration_0002_cohort_snapshot.sql"),
            (3, "candle_metrics", "migration_0003_candle_metrics.sql"),
        ):
            sql = (Path(__file__).resolve().parents[1] / "db" / filename).read_text(
                encoding="utf-8"
            )
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migration (version, name, applied_at) VALUES (?,?,?)",
                (version, name, LAUNCH_TS),
            )
        conn.execute("PRAGMA user_version = 3")
        conn.execute(
            "INSERT INTO token (mint, launch_ts, launch_day, state, created_at, updated_at)"
            " VALUES (?,?,?,'OBSERVING',?,?)",
            (MINT, LAUNCH_TS, "2026-12-04", LAUNCH_TS, LAUNCH_TS),
        )
        conn.execute(
            "INSERT INTO metric (mint, metric, horizon, status, value, bucket_ts, computed_at)"
            " VALUES (?, 'price_change', '1h', 'COMPUTED', 0.41, ?, ?)",
            (MINT, LAUNCH_TS + 3600, LAUNCH_TS),
        )
        conn.commit()
    finally:
        conn.close()


def test_migration_0004_adds_the_tables_and_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "v3.db"
    _build_v3_database(path)

    conn = connect(path)
    try:
        assert schema_version(conn) == 3
        applied = migrate(conn)
        assert applied == [4]
        assert schema_version(conn) == 4
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert conn.execute("SELECT count(*) FROM token").fetchone()[0] == 1
        assert conn.execute(
            "SELECT value FROM metric WHERE metric = 'price_change'"
        ).fetchone()[0] == pytest.approx(0.41)
        for table in ("pool_flow_snapshot", "pool_reserve"):
            assert conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()[0] == 1
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        # Running again applies nothing.
        assert migrate(conn) == []
    finally:
        conn.close()


def test_observations_cascade_when_the_pool_goes(db: sqlite3.Connection) -> None:
    _seed_pool(db)
    record_observations(db, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW)

    db.execute("DELETE FROM token WHERE mint = ?", (MINT,))

    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 0


# --------------------------------------------------------------------------- #
# backup and restore
# --------------------------------------------------------------------------- #
def test_backup_and_restore_include_the_new_tables(
    file_db: sqlite3.Connection, tmp_path: Path
) -> None:
    add_run(file_db)
    add_token_with_pool(file_db)
    record_observations(file_db, [_item()], source="new_pools", observed_ts=NOW,
                        retrieved_at=NOW)
    backup = backup_database(file_db, tmp_path / "backups" / "rigzy-20261211.db")

    restored_path = tmp_path / "restored.db"
    restore_database(backup, restored_path)
    restored = sqlite3.connect(str(restored_path))
    try:
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 4
        assert restored.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 3
        assert restored.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 1
    finally:
        restored.close()


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
@pytest.fixture
def flow_client(file_db: sqlite3.Connection, tmp_path: Path):
    add_run(file_db)
    add_token_with_pool(file_db)
    app = create_app(tmp_path / "rigzy.db")
    with TestClient(app) as client:
        yield client, file_db


def test_api_flow_block_is_unavailable_before_collection(flow_client) -> None:
    client, _ = flow_client

    body = client.get(f"/api/tokens/{MINT}").json()

    assert body["flow"]["available"] is False
    assert body["flow"]["windows"] == {}
    assert body["flow"]["reserve"] is None
    assert body["flow"]["observations"] == 0
    assert body["flow"]["observed_at"] is None


def test_api_flow_block_carries_values_times_and_coverage(flow_client) -> None:
    client, conn = flow_client
    record_observations(conn, [_item()], source="new_pools", observed_ts=NOW, retrieved_at=NOW)
    record_observations(
        conn,
        [_item(reserve="50000")],
        source="new_pools",
        observed_ts=NOW + 1800,
        retrieved_at=NOW + 1800,
    )

    body = client.get(f"/api/tokens/{MINT}").json()["flow"]

    assert body["available"] is True
    assert body["observations"] == 2
    assert body["observed_at"] == _iso(NOW + 1800)
    assert body["first_observed_at"] == _iso(NOW)
    h24 = body["windows"]["h24"]
    assert h24["buys"] == 30 and h24["sells"] == 10
    assert h24["buy_share"] == pytest.approx(0.75)
    assert h24["unique_traders"] == 25
    assert h24["volume_usd"] == pytest.approx(1000.75)
    assert h24["source"] == "new_pools"
    assert h24["observed_at"] == _iso(NOW + 1800)
    assert body["reserve"]["observations"] == 2
    assert body["reserve"]["first_reserve_usd"] == pytest.approx(41230.5)
    assert body["reserve"]["last_reserve_usd"] == pytest.approx(50000)
    assert body["reserve"]["change_ratio"] == pytest.approx(50000 / 41230.5 - 1)
    assert "no earlier value exists" in body["reserve"]["coverage_note"]


def test_api_flow_share_is_absent_when_both_counts_are_zero(flow_client) -> None:
    client, conn = flow_client
    item = _item()
    item["attributes"]["transactions"]["h24"].update({"buys": 0, "sells": 0})
    record_observations(conn, [item], source="new_pools", observed_ts=NOW, retrieved_at=NOW)

    h24 = client.get(f"/api/tokens/{MINT}").json()["flow"]["windows"]["h24"]

    assert h24["buy_share"] is None
    assert h24["buys"] == 0


# --------------------------------------------------------------------------- #
# existing pipeline regression
# --------------------------------------------------------------------------- #
class _FakeClient:
    run_id: str | None = None

    def set_run_id(self, run_id: str) -> None:
        self.run_id = run_id


class _FakeResponse:
    def __init__(self, body: dict, fetched_at: int) -> None:
        self.body = body
        self.fetched_at = fetched_at


class _FakeApi:
    """Only what ``discover`` touches: the client identity and one feed method."""

    def __init__(self, items: list[dict], fetched_at: int) -> None:
        self.client = _FakeClient()
        self.items = items
        self.fetched_at = fetched_at

    def new_pools(self, page: int = 1) -> Page:
        body = {"data": self.items, "meta": {}, "included": []}
        return Page(items=self.items, meta={}, response=_FakeResponse(body, self.fetched_at))


def test_discovery_records_flow_without_an_extra_request(db: sqlite3.Connection) -> None:
    api = _FakeApi([_item(created_ts=NOW - 3600)], fetched_at=NOW - 60)

    result = run_discovery(
        db,
        api,
        DiscoveryOptions(sources=("new_pools",), pages=1),
        now=NOW,
    )

    assert result.outcome == "ok"
    assert result.counters["calls"] == 0
    assert db.execute("SELECT count(*) FROM pool").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM pool_reserve").fetchone()[0] == 1
    row = db.execute("SELECT observed_ts FROM pool_reserve").fetchone()
    assert row[0] == NOW - 60
    assert {row[0] for row in db.execute("SELECT DISTINCT window FROM pool_flow_snapshot")} <= set(
        FLOW_WINDOWS
    )
