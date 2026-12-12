"""P3 — cross-pool activity.

The arithmetic is tested without a database (it is a pure function over rows), and the read path is
tested through the real API and real SQL: pool grouping by mint, per-pool dedupe inside one
period, window separation, missing values, canonical separation, multiple DEXes and coverage.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db import repo
from backend.engine.cross_pool import BUCKET_SECONDS, MAX_PERIODS, aggregate, period_start
from backend.tests.helpers import (
    LAUNCH_TS,
    MINT,
    MINT_B,
    POOL,
    POOL_B,
    POOL_C,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)

NOW = int(datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc).timestamp())
HOUR = 3600


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(
    *,
    pool: str = POOL,
    window: str = "h24",
    observed_ts: int = NOW,
    volume: float | None = 100.0,
    buys: int | None = 10,
    sells: int | None = 5,
    dex: str = "pumpswap",
    relation: str = "canonical",
) -> dict:
    return {
        "pool_address": pool,
        "window": window,
        "observed_ts": observed_ts,
        "volume_usd": volume,
        "buys": buys,
        "sells": sells,
        "dex": dex,
        "relation": relation,
    }


def _block(rows: list[dict], *, canonical_pool: str | None = POOL, pools_total: int = 2) -> dict:
    return aggregate(
        rows, canonical_pool=canonical_pool, pools_total=pools_total, pools_with_observations=2
    )


# --------------------------------------------------------------------------- #
# arithmetic
# --------------------------------------------------------------------------- #
def test_totals_sum_pools_inside_one_window_only() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=100.0, buys=10, sells=5),
            _row(pool=POOL_B, volume=50.0, buys=4, sells=1, relation="sibling"),
            _row(pool=POOL, window="h1", volume=7.0, buys=2, sells=1),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["volume_usd"] == pytest.approx(150.0)
    assert h24["buys"] == 14 and h24["sells"] == 6
    assert h24["buy_share"] == pytest.approx(14 / 20)
    assert block["windows"]["h1"]["volume_usd"] == pytest.approx(7.0)
    # h1 is not added into h24.
    assert h24["volume_usd"] != pytest.approx(157.0)


def test_a_pool_is_counted_once_per_period() -> None:
    block = _block(
        [
            _row(pool=POOL, observed_ts=NOW, volume=100.0),
            _row(pool=POOL, observed_ts=NOW + 60, volume=100.0),
            _row(pool=POOL_B, observed_ts=NOW + 120, volume=50.0, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["pools_observed"] == 2
    assert h24["volume_usd"] == pytest.approx(150.0)
    # The newest row of each pool wins, and the period is labelled with the newest instant.
    assert h24["observed_ts"] == NOW + 120
    assert {p["address"]: p["volume_usd"] for p in h24["pools"]}[POOL] == pytest.approx(100.0)


def test_observations_in_different_periods_are_never_added() -> None:
    older = NOW - BUCKET_SECONDS * 2
    mixed = _block(
        [
            _row(pool=POOL, observed_ts=older, volume=10.0),
            _row(pool=POOL, observed_ts=NOW, volume=400.0),
        ]
    )
    h24 = mixed["windows"]["h24"]
    assert h24["volume_usd"] == pytest.approx(400.0)
    assert h24["pools_observed"] == 1
    assert h24["observed_at"] == _iso(NOW)


def test_missing_value_stays_null_and_marks_the_window_partial() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=100.0),
            _row(pool=POOL_B, volume=None, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["volume_usd"] is None
    assert h24["pools_missing_volume"] == 1
    assert h24["partial"] is True
    assert h24["pools_observed"] == 2
    # A pool with no volume keeps no share.
    shares = {p["address"]: p["volume_share"] for p in h24["pools"]}
    assert shares[POOL_B] is None


def test_zero_total_has_no_largest_pool_and_no_buy_share() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=0.0, buys=0, sells=0),
            _row(pool=POOL_B, volume=0.0, buys=0, sells=0, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["volume_usd"] == 0.0
    assert h24["buy_share"] is None
    assert h24["largest_pool_share"] is None
    assert all(p["volume_share"] is None for p in h24["pools"])


def test_largest_pool_share_is_the_concentration_measure() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=75.0),
            _row(pool=POOL_B, volume=25.0, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["largest_pool_address"] == POOL
    assert h24["largest_pool_share"] == pytest.approx(0.75)
    shares = {p["address"]: p["volume_share"] for p in h24["pools"]}
    assert shares[POOL] == pytest.approx(0.75)
    assert shares[POOL_B] == pytest.approx(0.25)


def test_canonical_pool_is_shown_separately_and_not_counted_twice() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=80.0, buys=8, sells=2),
            _row(pool=POOL_B, volume=20.0, buys=2, sells=2, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["volume_usd"] == pytest.approx(100.0)
    assert h24["canonical"]["address"] == POOL
    assert h24["canonical"]["volume_usd"] == pytest.approx(80.0)
    assert h24["canonical"]["share_of_total"] == pytest.approx(0.8)
    assert sum(p["volume_usd"] for p in h24["pools"]) == pytest.approx(100.0)


def test_canonical_is_absent_when_the_launch_pool_has_no_row() -> None:
    block = _block([_row(pool=POOL_B, volume=20.0, relation="sibling")])

    canonical = block["windows"]["h24"]["canonical"]
    assert canonical["address"] == POOL
    assert canonical["volume_usd"] is None
    assert canonical["share_of_total"] is None


def test_history_compares_periods_oldest_last_and_keeps_six() -> None:
    rows = [
        _row(pool=POOL, observed_ts=NOW - BUCKET_SECONDS * index, volume=100.0 + index)
        for index in range(MAX_PERIODS + 3)
    ]
    h24 = _block(rows)["windows"]["h24"]

    assert len(h24["history"]) == MAX_PERIODS
    newest, older = h24["history"][0], h24["history"][1]
    assert newest["volume_usd"] == pytest.approx(100.0)
    assert older["volume_usd"] == pytest.approx(101.0)
    assert newest["volume_change_usd"] == pytest.approx(-1.0)
    assert newest["volume_change_ratio"] == pytest.approx(-1 / 101)
    # The oldest kept period has nothing to compare with yet.
    assert h24["history"][-1]["volume_change_usd"] is None


def test_coverage_is_incomplete_when_a_known_pool_has_no_observation() -> None:
    block = _block([_row(pool=POOL, volume=10.0)], pools_total=3)

    h24 = block["windows"]["h24"]
    assert h24["pools_observed"] == 1
    assert h24["pools_total"] == 3
    assert h24["complete"] is False
    assert "not token-wide" in h24["coverage_note"]


def test_complete_when_every_known_pool_contributes() -> None:
    block = _block(
        [
            _row(pool=POOL, volume=10.0),
            _row(pool=POOL_B, volume=5.0, relation="sibling"),
        ]
    )

    h24 = block["windows"]["h24"]
    assert h24["complete"] is True
    assert "all known pools" in h24["coverage_note"]


def test_empty_input_is_unavailable_not_zero() -> None:
    block = _block([], pools_total=1)

    assert block["available"] is False
    assert block["windows"] == {}
    assert block["observed_at"] is None


def test_period_floor_puts_one_minute_apart_in_the_same_period() -> None:
    assert period_start(NOW) == period_start(NOW + 60)
    assert period_start(NOW) != period_start(NOW + BUCKET_SECONDS)


# --------------------------------------------------------------------------- #
# SQL: grouping, dedupe, DEX and mint isolation
# --------------------------------------------------------------------------- #
def _seed_flow(
    conn: sqlite3.Connection,
    *,
    pool: str,
    window: str = "h24",
    observed_ts: int = NOW,
    volume: float | None = 100.0,
    buys: int | None = 10,
    sells: int | None = 4,
    dex: str = "pumpswap",
) -> None:
    conn.execute(
        "INSERT INTO pool_flow_snapshot (pool_address, observed_ts, window, buys, sells,"
        " volume_usd, source, retrieved_at) VALUES (?,?,?,?,?,?,'new_pools',?)",
        (pool, observed_ts, window, buys, sells, volume, observed_ts),
    )


def _two_pool_token(conn: sqlite3.Connection) -> None:
    add_run(conn)
    add_token_with_pool(conn)
    add_pool(conn, POOL_B, mint=MINT, relation="sibling", dex="raydium",
             created_ts=LAUNCH_TS + HOUR)


def test_repo_returns_each_pool_once_per_period_across_dexes(db: sqlite3.Connection) -> None:
    _two_pool_token(db)
    _seed_flow(db, pool=POOL, observed_ts=NOW, volume=100.0, dex="pumpswap")
    _seed_flow(db, pool=POOL, observed_ts=NOW + 30, volume=100.0, dex="pumpswap")
    _seed_flow(db, pool=POOL_B, observed_ts=NOW + 90, volume=50.0, dex="raydium")

    rows = repo.cross_pool_flow(db, MINT, bucket_seconds=BUCKET_SECONDS, max_periods=MAX_PERIODS)

    assert len(rows) == 2
    assert {row["pool_address"] for row in rows} == {POOL, POOL_B}
    assert {row["dex"] for row in rows} == {"pumpswap", "raydium"}
    newest = next(row for row in rows if row["pool_address"] == POOL)
    assert newest["observed_ts"] == NOW + 30


def test_repo_ignores_pools_of_another_mint(db: sqlite3.Connection) -> None:
    _two_pool_token(db)
    add_token(db, MINT_B, launch_ts=LAUNCH_TS)
    add_pool(db, POOL_C, mint=MINT_B, relation="canonical")
    _seed_flow(db, pool=POOL, volume=10.0)
    _seed_flow(db, pool=POOL_C, volume=999.0)

    rows = repo.cross_pool_flow(db, MINT, bucket_seconds=BUCKET_SECONDS, max_periods=MAX_PERIODS)

    assert {row["pool_address"] for row in rows} == {POOL}


def test_repo_limits_to_the_newest_periods_per_window(db: sqlite3.Connection) -> None:
    _two_pool_token(db)
    for index in range(MAX_PERIODS + 2):
        _seed_flow(db, pool=POOL, observed_ts=NOW - index * BUCKET_SECONDS, volume=1.0)

    rows = repo.cross_pool_flow(db, MINT, bucket_seconds=BUCKET_SECONDS, max_periods=MAX_PERIODS)

    assert len({row["bucket_ts"] for row in rows}) == MAX_PERIODS


def test_repo_coverage_counts_pools_and_observed_pools(db: sqlite3.Connection) -> None:
    _two_pool_token(db)
    _seed_flow(db, pool=POOL)

    coverage = repo.cross_pool_coverage(db, MINT)

    assert coverage == {"pools_total": 2, "pools_with_observations": 1}


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
@pytest.fixture
def client(file_db: sqlite3.Connection, tmp_path: Path):
    _two_pool_token(file_db)
    app = create_app(tmp_path / "rigzy.db")
    with TestClient(app) as test_client:
        yield test_client, file_db


def test_api_cross_pool_is_unavailable_before_collection(client) -> None:
    test_client, _ = client

    body = test_client.get(f"/api/tokens/{MINT}").json()["cross_pool"]

    assert body["available"] is False
    assert body["windows"] == {}
    assert body["pools_total"] == 2
    assert body["pools_with_observations"] == 0
    assert body["observed_at"] is None


def test_api_cross_pool_carries_totals_shares_and_coverage(client) -> None:
    test_client, conn = client
    _seed_flow(conn, pool=POOL, volume=80.0, buys=8, sells=2)
    _seed_flow(conn, pool=POOL_B, volume=20.0, buys=2, sells=2, dex="raydium")

    body = test_client.get(f"/api/tokens/{MINT}").json()["cross_pool"]

    assert body["available"] is True
    assert body["canonical_pool"] == POOL
    assert body["observed_at"] == _iso(NOW)
    h24 = body["windows"]["h24"]
    assert h24["volume_usd"] == pytest.approx(100.0)
    assert h24["buys"] == 10 and h24["sells"] == 4
    assert h24["buy_share"] == pytest.approx(10 / 14)
    assert h24["complete"] is True
    assert h24["pools_observed"] == 2
    assert h24["largest_pool_address"] == POOL
    assert h24["largest_pool_share"] == pytest.approx(0.8)
    assert h24["canonical"]["volume_usd"] == pytest.approx(80.0)
    assert h24["canonical"]["share_of_total"] == pytest.approx(0.8)
    assert body["pools_with_observations"] == 2
    assert {pool["dex"] for pool in h24["pools"]} == {"pumpswap", "raydium"}
    assert len(h24["history"]) == 1
    # P2's own block is untouched.
    assert "windows" in test_client.get(f"/api/tokens/{MINT}").json()["flow"]


def test_api_cross_pool_marks_incomplete_coverage(client) -> None:
    test_client, conn = client
    _seed_flow(conn, pool=POOL, volume=80.0)

    h24 = test_client.get(f"/api/tokens/{MINT}").json()["cross_pool"]["windows"]["h24"]

    assert h24["complete"] is False
    assert h24["pools_observed"] == 1
    assert h24["pools_total"] == 2
    assert "not token-wide" in h24["coverage_note"]


def test_api_cross_pool_history_changes_between_periods(client) -> None:
    test_client, conn = client
    _seed_flow(conn, pool=POOL, observed_ts=NOW - BUCKET_SECONDS, volume=50.0)
    _seed_flow(conn, pool=POOL, observed_ts=NOW, volume=75.0)

    h24 = test_client.get(f"/api/tokens/{MINT}").json()["cross_pool"]["windows"]["h24"]

    assert len(h24["history"]) == 2
    assert h24["history"][0]["volume_usd"] == pytest.approx(75.0)
    assert h24["history"][0]["volume_change_usd"] == pytest.approx(25.0)
    assert h24["history"][0]["volume_change_ratio"] == pytest.approx(0.5)
    assert h24["history"][1]["volume_change_usd"] is None
