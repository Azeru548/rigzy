"""Fixture builders shared by the M0 tests.

Values mirror the real examples used throughout the Phase 2 documents (the same mints and
pools that appear in the pre-build evidence), so a failing test reads like a real row.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

#: Launch instant taken from the spec's worked example (2026-12-04T00:13:20Z).
LAUNCH = datetime(2026, 12, 4, 0, 13, 20, tzinfo=timezone.utc)
LAUNCH_TS = int(LAUNCH.timestamp())
LAUNCH_HOUR = LAUNCH_TS - (LAUNCH_TS % 3600)
LAUNCH_DAY = LAUNCH.strftime("%Y-%m-%d")

MINT = "4nudep46jxo3zfFX17dtVGDSrw2PGGHuVioxXLbypump"
MINT_B = "2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump"
POOL = "6QBZTrQjWFe5o57yVivdHbjizXoWRV4pw5nZ9iCSgBby"
POOL_B = "2SsqUyn6b56CVFYPuntD7Yjz9XMZVVjEq6CFySjof46c"
POOL_C = "HLXa8TgMpY2Q3FCHDRHuYteAgF12H2aeSeweSr72pump"

HOUR = 3600
DAY = 86400

#: A value that must never appear in an exception, a log line, a cache row or a URL.
TEST_API_KEY = "cg-secret-key-0123456789"


def add_run(conn: sqlite3.Connection, run_id: str = "observe-20261204T0230Z-abcd1234") -> str:
    conn.execute(
        "INSERT OR IGNORE INTO ingest_run (run_id, job, started_at, outcome) VALUES (?, 'observe', ?, 'ok')",
        (run_id, LAUNCH_TS),
    )
    return run_id


def add_token(
    conn: sqlite3.Connection,
    mint: str = MINT,
    *,
    launch_ts: int = LAUNCH_TS,
    launch_day: str | None = None,
    state: str = "OBSERVING",
    canonical_pool: str | None = None,
    confidence: str | None = "HIGH",
    symbol: str | None = "Jesus",
) -> str:
    conn.execute(
        "INSERT INTO token (mint, symbol, launch_ts, launch_day, canonical_pool, identity_confidence,"
        " state, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            mint,
            symbol,
            launch_ts,
            launch_day or datetime.fromtimestamp(launch_ts, timezone.utc).strftime("%Y-%m-%d"),
            canonical_pool,
            confidence,
            state,
            launch_ts,
            launch_ts,
        ),
    )
    return mint


def add_pool(
    conn: sqlite3.Connection,
    address: str = POOL,
    *,
    mint: str = MINT,
    created_ts: int = LAUNCH_HOUR,
    relation: str = "canonical",
    dex: str = "pumpswap",
    quote_class: str = "SOL",
    reserve_usd_current: float | None = 41230.5,
) -> str:
    conn.execute(
        "INSERT INTO pool (address, mint, dex, quote_symbol, quote_class, created_ts, relation,"
        " reserve_usd_current, reserve_usd_at, page_index, first_seen_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,1,?,?)",
        (
            address,
            mint,
            dex,
            "SOL",
            quote_class,
            created_ts,
            relation,
            reserve_usd_current,
            LAUNCH_TS,
            LAUNCH_TS,
            LAUNCH_TS,
        ),
    )
    return address


def add_token_with_pool(conn: sqlite3.Connection, **kwargs) -> tuple[str, str]:
    """Create a resolved token whose canonical pool is its earliest pool."""
    mint = kwargs.pop("mint", MINT)
    pool = kwargs.pop("pool", POOL)
    launch_ts = kwargs.pop("launch_ts", LAUNCH_TS)
    state = kwargs.pop("state", "OBSERVING")
    created_ts = launch_ts - (launch_ts % HOUR)

    add_token(conn, mint, launch_ts=launch_ts, state=state)
    add_pool(conn, pool, mint=mint, created_ts=created_ts)
    conn.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (pool, mint))
    return mint, pool


def add_metric(
    conn: sqlite3.Connection,
    mint: str = MINT,
    metric: str = "price_change",
    horizon: str = "1h",
    *,
    status: str = "COMPUTED",
    value: float | None = 0.41,
    bucket_ts: int | None = None,
    series_scope: str | None = "token",
            computed_at: int | None = None,
        run_id: str | None = None,
    ) -> None:
    if status != "COMPUTED":
        value = None
        if bucket_ts is None and status == "GAP":
            bucket_ts = LAUNCH_HOUR + HOUR
    if bucket_ts is None:
        bucket_ts = LAUNCH_HOUR + HOUR
    conn.execute(
        "INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
        " computed_at, retrieved_at, run_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            mint,
            metric,
            horizon,
            status,
            value,
            series_scope,
            bucket_ts,
            computed_at or (LAUNCH_TS + HOUR),
            LAUNCH_TS + HOUR,
            run_id,
        ),
    )


def add_component(
    conn: sqlite3.Connection,
    mint: str = MINT,
    metric: str = "price_change",
    horizon: str = "1h",
    name: str = "entry",
    value: float = 0.0000012,
    bucket_ts: int | None = None,
) -> None:
    conn.execute(
        "INSERT INTO metric_component (mint, metric, horizon, name, value, bucket_ts)"
        " VALUES (?,?,?,?,?,?)",
        (mint, metric, horizon, name, value, bucket_ts),
    )


def add_candle(
    conn: sqlite3.Connection,
    *,
    series_scope: str = "token",
    subject: str = MINT,
    timeframe: str = "hour",
    bucket_ts: int = LAUNCH_HOUR,
    close: float = 0.000002,
    volume_usd: float = 100.0,
    is_closed: int = 1,
    run_id: str = "observe-20261204T0230Z-abcd1234",
) -> None:
    conn.execute(
        "INSERT INTO candle (series_scope, subject, timeframe, bucket_ts, open, high, low, close,"
        " volume_usd, is_closed, retrieved_at, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            series_scope,
            subject,
            timeframe,
            bucket_ts,
            close,
            close,
            close,
            close,
            volume_usd,
            is_closed,
            LAUNCH_TS + HOUR,
            run_id,
        ),
    )
