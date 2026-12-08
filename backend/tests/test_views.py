"""Read views: the shapes /v1/launches, /v1/stats and the budget guard will consume."""

from __future__ import annotations

import sqlite3
import time

from backend.tests.helpers import (
    LAUNCH_DAY,
    LAUNCH_HOUR,
    LAUNCH_TS,
    MINT,
    MINT_B,
    add_component,
    add_metric,
    add_run,
    add_token,
    add_token_with_pool,
)


def _launch_row(db: sqlite3.Connection, mint: str = MINT) -> sqlite3.Row:
    return db.execute("SELECT * FROM v_launch_summary WHERE mint = ?", (mint,)).fetchone()


def test_launch_summary_joins_identity_pool_and_horizons(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token_with_pool(db)
    add_metric(db, horizon="1h", value=0.41)

    row = _launch_row(db)
    assert row["symbol"] == "Jesus"
    assert row["launch_day"] == LAUNCH_DAY
    assert row["state"] == "OBSERVING"
    assert row["dex"] == "pumpswap"
    assert row["quote_class"] == "SOL"
    assert (row["s_1h"], row["v_1h"]) == ("COMPUTED", 0.41)


def test_launch_summary_reports_status_without_a_value(db: sqlite3.Connection) -> None:
    """A GAP must surface as GAP with a null value — never as zero (AC5)."""
    add_run(db)
    add_token_with_pool(db)
    add_metric(db, horizon="24h", status="GAP")
    row = _launch_row(db)
    assert row["s_24h"] == "GAP"
    assert row["v_24h"] is None


def test_launch_summary_has_null_columns_for_unmeasured_horizons(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token_with_pool(db)
    add_metric(db, horizon="1h")
    row = _launch_row(db)
    assert row["s_6h"] is None and row["v_6h"] is None
    assert row["s_7d"] is None and row["v_7d"] is None


def test_launch_summary_includes_unresolved_tokens(db: sqlite3.Connection) -> None:
    add_token(db, MINT_B, state="DISCOVERED", canonical_pool=None, confidence=None, symbol=None)
    row = _launch_row(db, MINT_B)
    assert row is not None
    assert row["state"] == "DISCOVERED"
    assert row["dex"] is None
    assert row["s_1h"] is None


def test_launch_summary_does_not_duplicate_tokens(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token_with_pool(db)
    for horizon, value in (("1h", 0.4), ("6h", 2.1), ("24h", 7.1)):
        add_metric(db, horizon=horizon, value=value)
    assert db.execute("SELECT count(*) FROM v_launch_summary").fetchone()[0] == 1


def test_volume_view_exposes_day_one_and_day_seven(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="volume_decay", horizon="", value=0.1594, series_scope="pool")
    add_component(db, metric="volume_decay", horizon="", name="v0_partial", value=182340.0)
    add_component(db, metric="volume_decay", horizon="", name="v1", value=96012.0,
                  bucket_ts=LAUNCH_HOUR + 86400)
    add_component(db, metric="volume_decay", horizon="", name="v7", value=15300.0)

    row = db.execute("SELECT * FROM v_volume WHERE mint = ?", (MINT,)).fetchone()
    assert row["v0_partial"] == 182340.0
    assert row["v1"] == 96012.0
    assert row["v7"] == 15300.0
    assert row["v30"] is None
    assert row["day1_bucket_ts"] == LAUNCH_HOUR + 86400


def test_volume_view_ignores_price_change_components(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, horizon="1h")
    add_component(db, name="entry", value=0.0000012)
    assert db.execute("SELECT count(*) FROM v_volume").fetchone()[0] == 0


def _add_request(db: sqlite3.Connection, *, cache_hit: int, status: int, at: int) -> None:
    db.execute(
        "INSERT INTO api_request (endpoint, path, http_status, cache_hit, requested_at)"
        " VALUES ('token_ohlcv', 'networks/solana/tokens/x/ohlcv/hour', ?, ?, ?)",
        (status, cache_hit, at),
    )


def test_budget_view_counts_only_network_calls(db: sqlite3.Connection) -> None:
    now = int(time.time())
    _add_request(db, cache_hit=0, status=200, at=now)
    _add_request(db, cache_hit=0, status=200, at=now - 60)
    _add_request(db, cache_hit=1, status=200, at=now)  # cache hit: costs nothing

    row = db.execute("SELECT * FROM v_api_budget").fetchone()
    assert row["calls_last_hour"] == 2
    assert row["calls_last_day"] == 2


def test_budget_view_separates_day_window_and_rate_limits(db: sqlite3.Connection) -> None:
    now = int(time.time())
    _add_request(db, cache_hit=0, status=200, at=now)
    _add_request(db, cache_hit=0, status=429, at=now)
    _add_request(db, cache_hit=0, status=200, at=now - 7200)      # today, not this hour
    _add_request(db, cache_hit=0, status=200, at=now - 2 * 86400)  # outside the day window

    row = db.execute("SELECT * FROM v_api_budget").fetchone()
    assert row["calls_last_hour"] == 2
    assert row["calls_last_day"] == 3
    assert row["rate_limited_last_hour"] == 1


def test_budget_view_is_zero_on_an_empty_database(db: sqlite3.Connection) -> None:
    row = db.execute("SELECT * FROM v_api_budget").fetchone()
    assert (row["calls_last_hour"], row["calls_last_day"], row["rate_limited_last_hour"]) == (0, 0, 0)


def test_launch_day_is_a_calendar_day_for_paging(db: sqlite3.Connection) -> None:
    """The launches view pages by launch_day; the token's day must be the UTC launch date."""
    add_token(db, launch_ts=LAUNCH_TS)
    days = [r[0] for r in db.execute("SELECT DISTINCT launch_day FROM v_launch_summary")]
    assert days == [LAUNCH_DAY]
