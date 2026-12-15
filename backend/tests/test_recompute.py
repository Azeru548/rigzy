"""Offline P1 recomputation: stored candles in, metric rows out, no network and no credit.

The job must be safe to run on any database. These tests prove four things:

* it writes only the four P1 metric rows (no candle, token, run or ledger row);
* it keeps the retrieval time and run id of an existing row, because it fetched nothing;
* it is idempotent, and ``--dry-run`` writes nothing;
* it uses the same token/pool scope rule as ``observe``.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.jobs.recompute import (
    P1_METRICS,
    RecomputeOptions,
    main,
    recompute,
)
from backend.sources.endpoints import InvalidIdentifier
from backend.tests.helpers import DAY, HOUR, MINT, POOL, add_run, add_token_with_pool

LAUNCH = int(datetime(2026, 12, 4, 0, 0, 0, tzinfo=timezone.utc).timestamp())
RUN_ID = "observe-20261204T0230Z-abcd1234"


def candle(
    conn: sqlite3.Connection,
    *,
    ts: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    scope: str = "token",
    subject: str = MINT,
) -> None:
    conn.execute(
        "INSERT INTO candle (series_scope, subject, timeframe, bucket_ts, open, high, low,"
        " close, volume_usd, is_closed, retrieved_at, run_id)"
        " VALUES (?,?, 'hour', ?, ?, ?, ?, ?, 100.0, 1, ?, ?)",
        (scope, subject, ts, open_, high, low, close, LAUNCH + 100, RUN_ID),
    )


def flat_series(conn: sqlite3.Connection, *, count: int = 24, **kwargs) -> None:
    for index in range(count):
        candle(
            conn,
            ts=LAUNCH + index * HOUR,
            open_=1.0,
            high=1.0,
            low=1.0,
            close=1.0,
            **kwargs,
        )


def rows(conn: sqlite3.Connection, mint: str = MINT) -> dict[str, sqlite3.Row]:
    return {
        row["metric"]: row
        for row in conn.execute(
            "SELECT * FROM metric WHERE mint = ? AND metric IN"
            " ('intraday_range','volatility','max_drawdown','time_to_peak')",
            (mint,),
        )
    }


def test_recomputes_the_four_metrics_from_stored_candles_only(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)
    db.execute("UPDATE candle SET high = 2.0 WHERE bucket_ts = ?", (LAUNCH + 3 * HOUR,))
    db.execute("UPDATE candle SET low = 0.5 WHERE bucket_ts = ?", (LAUNCH + 7 * HOUR,))
    before_candles = db.execute("SELECT count(*) FROM candle").fetchone()[0]
    before_calls = db.execute("SELECT count(*) FROM api_request").fetchone()[0]
    before_runs = db.execute("SELECT count(*) FROM ingest_run").fetchone()[0]

    result = recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)

    written = rows(db, mint)
    assert set(written) == set(P1_METRICS)
    assert result.rows_written == 4
    assert written["intraday_range"]["status"] == "COMPUTED"
    assert written["intraday_range"]["value"] == pytest.approx(1.5)
    assert written["volatility"]["status"] == "COMPUTED"
    assert written["max_drawdown"]["value"] == pytest.approx(0.0)
    assert written["time_to_peak"]["value"] == pytest.approx(0.0)

    # Nothing else moved: no candle rewrite, no ledger row, no run row.
    assert db.execute("SELECT count(*) FROM candle").fetchone()[0] == before_candles
    assert db.execute("SELECT count(*) FROM api_request").fetchone()[0] == before_calls
    assert db.execute("SELECT count(*) FROM ingest_run").fetchone()[0] == before_runs

    # The recompute fetched nothing, so it claims no retrieval and no run.
    for row in written.values():
        assert row["retrieved_at"] is None
        assert row["run_id"] is None
        assert row["computed_at"] == LAUNCH + 24 * HOUR


def test_recompute_keeps_the_provenance_of_an_observed_row(db: sqlite3.Connection) -> None:
    add_run(db, RUN_ID)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)
    # An earlier observe run recorded provenance for this metric.
    db.execute(
        "INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
        " computed_at, retrieved_at, run_id) VALUES (?, 'intraday_range', '', 'COMPUTED', 9.9,"
        " 'token', ?, ?, ?, ?)",
        (mint, LAUNCH + HOUR, LAUNCH + HOUR, LAUNCH + 200, RUN_ID),
    )

    recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)

    row = rows(db, mint)["intraday_range"]
    assert row["value"] == pytest.approx(0.0)  # the stored series says a flat day
    assert row["retrieved_at"] == LAUNCH + 200  # the observation time survives
    assert row["run_id"] == RUN_ID


def test_second_recompute_is_idempotent(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)

    recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)
    first = {name: (row["value"], row["status"]) for name, row in rows(db, mint).items()}
    recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)
    second = {name: (row["value"], row["status"]) for name, row in rows(db, mint).items()}

    assert first == second
    assert len(rows(db, mint)) == 4


def test_dry_run_writes_nothing(db: sqlite3.Connection) -> None:
    add_run(db)
    add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)

    result = recompute(db, RecomputeOptions(dry_run=True), now=LAUNCH + 24 * HOUR)

    assert result.rows_written == 0
    assert rows(db) == {}
    assert result.tokens[0].status == "dry_run"
    assert result.tokens[0].metrics["intraday_range"] == "COMPUTED"


def test_a_token_without_candles_is_skipped(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)

    result = recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)

    assert result.rows_written == 0
    assert result.tokens[0].status == "skipped"
    assert rows(db, mint) == {}


def test_matching_pool_series_keeps_token_scope(db: sqlite3.Connection) -> None:
    add_run(db)
    mint, pool = add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)
    flat_series(db, scope="pool", subject=pool)

    recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)

    assert {row["series_scope"] for row in rows(db, mint).values()} == {"token"}


def test_disagreeing_pool_series_switches_every_row_to_pool_scope(
    db: sqlite3.Connection,
) -> None:
    """The same 1% gate as observe: one price source per token, never a mix."""
    add_run(db)
    mint, pool = add_token_with_pool(db, launch_ts=LAUNCH)
    flat_series(db)
    for index in range(24):
        candle(
            db,
            ts=LAUNCH + index * HOUR,
            open_=1.10,
            high=1.10,
            low=1.10,
            close=1.10,
            scope="pool",
            subject=pool,
        )

    recompute(db, RecomputeOptions(), now=LAUNCH + 24 * HOUR)

    written = rows(db, mint)
    assert {row["series_scope"] for row in written.values()} == {"pool"}
    # The pool series is flat at 1.10, so its entry is 1.10 and the range is zero.
    assert written["intraday_range"]["value"] == pytest.approx(0.0)
    assert written["intraday_range"]["status"] == "COMPUTED"


def test_limit_and_mint_selection(db: sqlite3.Connection) -> None:
    add_run(db)
    first, _pool = add_token_with_pool(db, mint=MINT, pool=POOL, launch_ts=LAUNCH)
    other = "2V1VcRwbu9qpdfApnZ8iMwX8dTjZJK8eRy55jR5Upump"
    add_token_with_pool(db, mint=other, pool="2SsqUyn6b56CVFYPuntD7Yjz9XMZVVjEq6CFySjof46c",
                        launch_ts=LAUNCH)
    flat_series(db)
    flat_series(db, subject=other)

    everything = recompute(db, RecomputeOptions(limit=2), now=LAUNCH + 24 * HOUR)
    assert len(everything.tokens) == 2
    assert set(rows(db, other)) == set(P1_METRICS)
    assert set(rows(db, first)) == set(P1_METRICS)

    only = recompute(db, RecomputeOptions(mints=(first,)), now=LAUNCH + 24 * HOUR)
    assert [t.mint for t in only.tokens] == [first]


def test_cli_runs_offline_and_writes_a_report(
    file_db: sqlite3.Connection, tmp_path: Path, capsys
) -> None:
    add_run(file_db)
    add_token_with_pool(file_db, launch_ts=LAUNCH)
    flat_series(file_db)
    file_db.commit()  # release the write transaction before a second connection opens
    report = tmp_path / "recompute.json"

    code = main(
        [
            "--db",
            str(tmp_path / "rigzy.db"),
            "--now",
            str(LAUNCH + 24 * HOUR),
            "--report",
            str(report),
        ]
    )

    assert code == 0
    assert "no API call" in capsys.readouterr().out
    assert '"offline": true' in report.read_text(encoding="utf-8")
    assert set(rows(file_db)) == set(P1_METRICS)
    assert file_db.execute("SELECT count(*) FROM api_request").fetchone()[0] == 0


def test_invalid_mint_is_rejected_before_any_read() -> None:
    with pytest.raises(InvalidIdentifier):
        RecomputeOptions(mints=("not-a-mint",))

# --------------------------------------------------------------------------- #
# Stale-metric recovery: price change, fallback, batches, rollback, zero calls
# --------------------------------------------------------------------------- #
from backend.jobs.recompute import _plan_token  # noqa: E402


def _all_rows(db, mint=MINT):
    return {
        (r["metric"], r["horizon"]): r
        for r in db.execute("SELECT * FROM metric WHERE mint = ?", (mint,))
    }


def _series(db, *, missing_launch=False, count=200, scope="token", subject=MINT, overrides=None):
    overrides = overrides or {}
    for index in range(count):
        if missing_launch and index == 0:
            continue
        ts = LAUNCH + index * HOUR
        open_ = overrides.get(index, 1.0 + index * 0.01)
        candle(db, ts=ts, open_=open_, high=open_ * 1.01, low=open_ * 0.99,
               close=open_ * 1.005, scope=scope, subject=subject)


def test_price_change_recomputed_and_provenance_kept(db):
    add_run(db, RUN_ID)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db)
    db.execute("INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
               " computed_at, retrieved_at, run_id) VALUES (?, 'price_change', '1h', 'COMPUTED',"
               " 9.9, 'token', ?, ?, ?, ?)", (mint, LAUNCH + HOUR, LAUNCH + HOUR, LAUNCH + 200, RUN_ID))
    result = recompute(db, RecomputeOptions(include_price_change=True), now=LAUNCH + 8 * DAY)
    written = _all_rows(db)
    assert written[("price_change", "1h")]["status"] == "COMPUTED"
    assert written[("price_change", "1h")]["value"] == pytest.approx((1.01 * 1.005) / 1.0 - 1)
    assert written[("price_change", "1h")]["retrieved_at"] == LAUNCH + 200
    assert written[("price_change", "1h")]["run_id"] == RUN_ID
    assert result.rows_written >= 5
    assert db.execute("SELECT count(*) FROM api_request").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM ingest_run WHERE job = 'recompute'").fetchone()[0] == 0


def test_missing_launch_hour_becomes_gap_not_a_later_entry(db):
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, missing_launch=True)
    result = recompute(db, RecomputeOptions(include_price_change=True), now=LAUNCH + 8 * DAY)
    written = _all_rows(db)
    assert written[("price_change", "1h")]["status"] == "GAP"
    assert written[("price_change", "1h")]["value"] is None
    assert written[("intraday_range", "")]["status"] == "GAP"
    change = [c for c in result.tokens[0].changes if c["metric"] == "price_change" and c["horizon"] == "1h"][0]
    assert change["new_status"] == "GAP" and change["entry_value"] is None


def test_gap_on_primary_falls_back_to_other_source(db):
    add_run(db)
    mint, pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, missing_launch=True)                      # token series lacks launch hour
    _series(db, scope="pool", subject=pool, count=24)     # pool series has it (flat entry 1.0)
    recompute(db, RecomputeOptions(include_price_change=True), now=LAUNCH + DAY)
    written = _all_rows(db)
    assert written[("price_change", "1h")]["status"] == "COMPUTED"
    assert written[("price_change", "1h")]["series_scope"] == "pool"


def test_canonical_change_without_pool_candles_is_blocked(db):
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, count=24)
    db.execute("INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
               " computed_at) VALUES (?, 'price_change', '1h', 'COMPUTED', 0.5, 'pool', ?, ?)",
               (mint, LAUNCH + HOUR, LAUNCH + HOUR))
    db.execute("UPDATE token SET updated_at = ? WHERE mint = ?", (LAUNCH + 2 * DAY, mint))
    db.execute("UPDATE token SET last_observed_at = ? WHERE mint = ?", (LAUNCH + DAY, mint))
    # No pool candles under the (new) canonical pool.
    result = recompute(db, RecomputeOptions(include_price_change=True), now=LAUNCH + 8 * DAY)
    assert result.tokens[0].status == "blocked"
    written = _all_rows(db)
    assert written[("price_change", "1h")]["value"] == pytest.approx(0.5)  # untouched


def test_batches_and_idempotency_and_dry_run(db):
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, count=24)
    dry = recompute(db, RecomputeOptions(dry_run=True, include_price_change=True, batch_size=5),
                    now=LAUNCH + DAY)
    assert dry.rows_written == 0 and _all_rows(db) == {}
    assert dry.batches_processed == 1
    recompute(db, RecomputeOptions(include_price_change=True, batch_size=5), now=LAUNCH + DAY)
    first = {k: (r["status"], r["value"]) for k, r in _all_rows(db).items()}
    recompute(db, RecomputeOptions(include_price_change=True, batch_size=5), now=LAUNCH + DAY)
    second = {k: (r["status"], r["value"]) for k, r in _all_rows(db).items()}
    assert first == second
    assert db.execute("SELECT count(*) FROM api_request").fetchone()[0] == 0


def test_failed_write_rolls_back_the_token(db, monkeypatch):
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, count=24)
    db.execute("INSERT INTO metric (mint, metric, horizon, status, value, series_scope, bucket_ts,"
               " computed_at) VALUES (?, 'price_change', '1h', 'COMPUTED', 0.5, 'token', ?, ?)",
               (mint, LAUNCH + HOUR, LAUNCH + HOUR))
    import backend.jobs.recompute as rec

    def boom(*a, **k):
        raise sqlite3.OperationalError("forced failure")

    monkeypatch.setattr(rec, "_upsert_metric", boom)
    result = recompute(db, RecomputeOptions(include_price_change=True), now=LAUNCH + DAY)
    assert result.tokens[0].status == "failed"
    written = _all_rows(db)
    assert written[("price_change", "1h")]["value"] == pytest.approx(0.5)  # unchanged


def test_exclude_metrics_and_only_price_change(db):
    add_run(db)
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _series(db, count=24)
    opts = RecomputeOptions(include_price_change=True, exclude_metrics=("max_drawdown", "time_to_peak"))
    recompute(db, opts, now=LAUNCH + DAY)
    written = _all_rows(db)
    assert ("max_drawdown", "") not in written and ("time_to_peak", "") not in written
    assert written[("price_change", "1h")]["status"] == "COMPUTED"
    opts2 = RecomputeOptions(include_price_change=True, only_metrics=("price_change",))
    result = recompute(db, opts2, now=LAUNCH + DAY)
    names = {c["metric"] for t in result.tokens for c in t.changes}
    assert names == {"price_change"}
