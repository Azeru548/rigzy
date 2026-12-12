"""CHECK constraints and natural keys: no rule from the data model may be weakened."""

from __future__ import annotations

import sqlite3

import pytest

from backend.tests.helpers import (
    LAUNCH_HOUR,
    LAUNCH_TS,
    MINT,
    POOL,
    add_component,
    add_candle,
    add_metric,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)


# --- metric status semantics -------------------------------------------------


@pytest.mark.parametrize(
    "status",
    ["NOT_YET_ELAPSED", "INSUFFICIENT_WINDOW", "GAP", "UNAVAILABLE",
     "UNDEFINED_BASIS", "NOT_COMPUTABLE_NO_DAY1_VOLUME"],
)
def test_non_computed_status_cannot_carry_a_value(db: sqlite3.Connection, status: str) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, value, bucket_ts, computed_at)"
            " VALUES (?, 'price_change', '1h', ?, 0.0, ?, ?)",
            (MINT, status, LAUNCH_HOUR, LAUNCH_TS),
        )


def test_computed_requires_a_value(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, computed_at)"
            " VALUES (?, 'price_change', '1h', 'COMPUTED', ?)",
            (MINT, LAUNCH_TS),
        )


def test_computed_requires_a_source_timestamp(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, value, computed_at)"
            " VALUES (?, 'price_change', '1h', 'COMPUTED', 0.4, ?)",
            (MINT, LAUNCH_TS),
        )


def test_unknown_status_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO metric (mint, metric, horizon, status, computed_at)"
            " VALUES (?, 'price_change', '1h', 'PENDING', ?)",
            (MINT, LAUNCH_TS),
        )


def test_price_change_requires_a_horizon(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_metric(db, metric="price_change", horizon="")


def test_non_horizon_metric_rejects_a_horizon(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_metric(db, metric="volume_decay", horizon="24h", series_scope="pool")


def test_volume_decay_is_stored_without_a_horizon(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="volume_decay", horizon="", value=0.16, series_scope="pool")
    row = db.execute("SELECT horizon, series_scope FROM metric WHERE metric = 'volume_decay'").fetchone()
    assert tuple(row) == ("", "pool")


def test_unknown_metric_name_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_metric(db, metric="liquidity_retention", horizon="")


@pytest.mark.parametrize(
    "metric", ["intraday_range", "volatility", "max_drawdown", "time_to_peak"]
)
def test_candle_metric_names_are_accepted_without_a_horizon(
    db: sqlite3.Connection, metric: str
) -> None:
    add_token(db)
    add_metric(db, metric=metric, horizon="", value=-0.5)
    row = db.execute("SELECT horizon, status FROM metric WHERE metric = ?", (metric,)).fetchone()
    assert tuple(row) == ("", "COMPUTED")


def test_candle_metric_rejects_a_horizon(db: sqlite3.Connection) -> None:
    """Only `price_change` carries a horizon; the new metrics must not weaken that rule."""
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_metric(db, metric="volatility", horizon="1h")


def test_candle_metric_components_are_accepted(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="max_drawdown", horizon="", value=-0.75)
    for name, value in (("peak", 4.0), ("trough", 1.0), ("window_seconds", 86400.0),
                        ("observed_buckets", 24.0), ("expected_buckets", 24.0)):
        add_component(db, metric="max_drawdown", horizon="", name=name, value=value)
    names = {
        row[0]
        for row in db.execute(
            "SELECT name FROM metric_component WHERE metric = 'max_drawdown'"
        )
    }
    assert names == {"peak", "trough", "window_seconds", "observed_buckets", "expected_buckets"}


def test_candle_metric_component_names_are_still_a_closed_list(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="volatility", horizon="", value=0.01)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_component(db, metric="volatility", horizon="", name="annualised", value=0.1)


# --- natural keys ------------------------------------------------------------


def test_metric_natural_key_is_unique(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_metric(db)


def test_metric_upsert_on_natural_key_keeps_one_row(db: sqlite3.Connection) -> None:
    """The documented idempotency pattern: re-running a job updates, never duplicates."""
    add_token(db)
    add_metric(db, value=0.41)
    db.execute(
        "INSERT INTO metric (mint, metric, horizon, status, value, bucket_ts, computed_at)"
        " VALUES (?, 'price_change', '1h', 'COMPUTED', 0.99, ?, ?)"
        " ON CONFLICT(mint, metric, horizon) DO UPDATE SET value = excluded.value",
        (MINT, LAUNCH_HOUR + 3600, LAUNCH_TS),
    )
    rows = db.execute("SELECT value FROM metric WHERE mint = ?", (MINT,)).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == 0.99


def test_token_mint_is_the_primary_key(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_token(db, symbol="Jesus (copy)")


def test_two_mints_may_share_a_symbol(db: sqlite3.Connection) -> None:
    """AC1: identity is the mint, never the symbol."""
    add_token(db, "4nudep46jxo3zfFX17dtVGDSrw2PGGHuVioxXLbypump", symbol="POPPY")
    add_token(db, "2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump", symbol="POPPY")
    assert db.execute("SELECT count(*) FROM token WHERE symbol = 'POPPY'").fetchone()[0] == 2


def test_pool_address_is_unique_across_mints(db: sqlite3.Connection) -> None:
    add_token(db, MINT)
    add_token(db, "2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump")
    add_pool(db, POOL, mint=MINT, relation="canonical")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_pool(db, POOL, mint="2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump")


def test_candle_natural_key_is_unique(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token(db)
    add_candle(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_candle(db, close=999.0)


def test_candle_accepts_a_distinct_bucket(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token(db)
    add_candle(db, bucket_ts=LAUNCH_HOUR)
    add_candle(db, bucket_ts=LAUNCH_HOUR + 3600)
    assert db.execute("SELECT count(*) FROM candle").fetchone()[0] == 2


def test_component_natural_key_is_unique(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db)
    add_component(db, name="entry")
    add_component(db, name="target", value=0.0000098)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_component(db, name="entry", value=1.0)


def test_token_flag_natural_key_is_unique(db: sqlite3.Connection) -> None:
    add_token(db)
    db.execute(
        "INSERT INTO token_flag (mint, flag, first_seen_at, last_seen_at) VALUES (?,?,?,?)",
        (MINT, "series_mismatch", LAUNCH_TS, LAUNCH_TS),
    )
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        db.execute(
            "INSERT INTO token_flag (mint, flag, first_seen_at, last_seen_at) VALUES (?,?,?,?)",
            (MINT, "series_mismatch", LAUNCH_TS + 1, LAUNCH_TS + 1),
        )


def test_cohort_cell_key_is_unique(db: sqlite3.Connection) -> None:
    sql = ("INSERT INTO cohort_cell (cell_key, horizon, launch_day, dex, quote_class, level,"
           " n_peers, n_computed, status, p50, computed_at)"
           " VALUES ('24h|2026-12-04|pumpswap|SOL','24h','2026-12-04','pumpswap','SOL',"
           "'EXACT',37,37,'COMPUTED',0.35,?)")
    db.execute(sql, (LAUNCH_TS,))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        db.execute(sql, (LAUNCH_TS,))


# --- enumerations and derived columns ---------------------------------------


def test_launch_day_must_be_derived_from_launch_ts(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_token(db, launch_day="2020-01-01")


def test_launch_day_accepts_the_utc_date(db: sqlite3.Connection) -> None:
    add_token(db, launch_day="2026-12-04")
    assert db.execute("SELECT launch_day FROM token").fetchone()[0] == "2026-12-04"


def test_unknown_token_state_is_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_token(db, state="SCORED")


def test_negative_observation_count_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("UPDATE token SET observation_count = -1 WHERE mint = ?", (MINT,))


def test_unknown_quote_class_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_pool(db, quote_class="USDT-ish")


def test_unknown_pool_relation_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_pool(db, relation="primary")


def test_unknown_candle_scope_is_rejected(db: sqlite3.Connection) -> None:
    add_run(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_candle(db, series_scope="pool_ohlcv", subject=POOL)


def test_open_candle_flag_is_boolean(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_candle(db, is_closed=2)


def test_unknown_component_name_is_rejected(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_component(db, name="liquidity")


def test_counters_must_be_valid_json(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO ingest_run (run_id, job, started_at, counters) VALUES ('r', 'observe', ?, 'not json')",
            (LAUNCH_TS,),
        )


def test_run_counters_default_to_an_empty_object(db: sqlite3.Connection) -> None:
    add_run(db)
    assert db.execute("SELECT counters FROM ingest_run").fetchone()[0] == "{}"


def test_unknown_ingest_job_is_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO ingest_run (run_id, job, started_at) VALUES ('r', 'scrape', ?)", (LAUNCH_TS,)
        )


def test_cache_hit_is_boolean(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO api_request (endpoint, path, cache_hit, requested_at) VALUES ('x','y',5,?)",
            (LAUNCH_TS,),
        )


def test_excluded_by_status_must_be_valid_json(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO cohort_cell (cell_key, horizon, launch_day, dex, quote_class, level,"
            " n_peers, n_computed, status, excluded_by_status, computed_at)"
            " VALUES ('k','1h','2026-12-04','*','*','WEEK',0,0,'ACCUMULATING','{',?)",
            (LAUNCH_TS,),
        )


def test_negative_peer_counts_are_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute(
            "INSERT INTO cohort_cell (cell_key, horizon, launch_day, dex, quote_class, level,"
            " n_peers, n_computed, status, computed_at)"
            " VALUES ('k','1h','2026-12-04','*','*','WEEK',-1,0,'ACCUMULATING',?)",
            (LAUNCH_TS,),
        )


def test_metrics_require_an_existing_token(db: sqlite3.Connection) -> None:
    """The FK is only meaningful because connect() turns it on."""
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        add_metric(db, mint="UnknownMint111111111111111111111111111111")


def test_candles_require_an_ingest_run(db: sqlite3.Connection) -> None:
    add_token(db)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        add_candle(db, run_id="missing-run")


def test_token_with_pool_is_a_valid_resolved_row(db: sqlite3.Connection, seeded: sqlite3.Connection) -> None:
    row = seeded.execute(
        "SELECT t.mint, t.state, p.relation FROM token t JOIN pool p ON p.address = t.canonical_pool"
    ).fetchone()
    assert tuple(row) == (MINT, "OBSERVING", "canonical")
