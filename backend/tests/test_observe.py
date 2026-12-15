"""M5 job tests: acquisition, persistence and the CLI-facing counters.

Each test runs the real client against a mocked transport on a real migrated database, so the
cache, the ledger, the budget guard and the per-mint transaction are all exercised; only the
network is replaced. The clock is explicit (``now=``), so the maturity gates are deterministic.
"""

from __future__ import annotations

import ast
import inspect
import json
from datetime import datetime, timezone

import pytest

from backend.jobs import observe as observe_module
from backend.jobs.observe import ObserveOptions, run_observation, select_work
from backend.sources.coingecko import CoinGeckoOnchain
from backend.tests.helpers import (
    DAY,
    HOUR,
    MINT_B,
    POOL,
    POOL_B,
    add_run,
    add_token,
    add_token_with_pool,
)
from backend.tests.httping import FakeClock, json_response, make_client, text_response

#: 2026-12-08T12:00:00Z — two days after the launch below, so 1h/6h/24h have elapsed.
NOW = int(datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc).timestamp())

#: 2026-12-06T10:00:00Z — on the hour, so the entry bucket is not partial.
LAUNCH = int(datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc).timestamp())

#: Nine days before ``NOW``: every horizon including 7d has elapsed.
MATURE = NOW - 9 * DAY

BASE = 1e-6
GROWTH = 0.01


def token_hour_path(mint: str) -> str:
    return f"networks/solana/tokens/{mint}/ohlcv/hour"


def pool_hour_path(pool: str) -> str:
    return f"networks/solana/pools/{pool}/ohlcv/hour"


def pool_day_path(pool: str) -> str:
    return f"networks/solana/pools/{pool}/ohlcv/day"


class Feeds:
    """A fake Onchain API that builds hourly and daily series from one clock."""

    def __init__(
        self,
        *,
        launch: int = LAUNCH,
        now: int = NOW,
        pool_gap: float = 0.0,
        pool_zero_buckets: tuple[int, ...] = (),
        day_volumes: dict[int, float] | None = None,
    ) -> None:
        self.launch = launch
        self.now = now
        self.pool_gap = pool_gap
        self.pool_zero = set(pool_zero_buckets)
        self.delay_hours: int = 0
        self.delay_days: int = 0
        self._calls: dict[str, int] = {}
        self.day_volumes = (
            {0: 1000.0, 1: 100.0, 7: 25.0} if day_volumes is None else day_volumes
        )
        self.overrides: dict[str, object] = {}
        self.paths: list[str] = []

    # -- bodies --------------------------------------------------------
    def _body(self, path: str, before_timestamp: int | None = None,
              first_call: bool = True) -> dict:
        timeframe = path.rsplit("/", 1)[-1]
        step = HOUR if timeframe == "hour" else DAY
        is_pool = "/pools/" in path
        real_start = self.launch - (self.launch % step)
        delay = (self.delay_hours * HOUR) if step == HOUR else (self.delay_days * DAY)
        # First page of a delayed series starts late. A later page (a backward probe)
        # returns the buckets before its before_timestamp, back to the real start.
        start = real_start + delay if first_call else real_start
        span = (8 if step == HOUR else 9) * DAY
        full_end = min(self.launch + span, self.now)
        if first_call:
            end = full_end if before_timestamp is None else min(full_end, before_timestamp)
            count = max(0, (end - start) // step) + 1  # inclusive, as before
        else:
            end_exclusive = before_timestamp if before_timestamp is not None else full_end + step
            count = max(0, (min(end_exclusive, full_end + step) - start) // step)
        rows = []
        for index in range(count):
            bucket = start + index * step
            ordinal = (bucket - real_start) // step
            open_price = BASE * (1 + GROWTH) ** ordinal
            close = open_price * (1 + GROWTH)
            if is_pool and self.pool_gap:
                open_price *= 1 + self.pool_gap
                close *= 1 + self.pool_gap
            if step == HOUR:
                volume = 0.0 if (is_pool and ordinal in self.pool_zero) else 100.0
            else:
                volume = self.day_volumes.get(ordinal, 10.0)
            rows.append(
                [bucket, open_price, max(open_price, close),
                 min(open_price, close), close, volume]
            )
        return {
            "data": {
                "id": "x",
                "type": "ohlcv_request_response",
                "attributes": {"ohlcv_list": rows},
            }
        }

    def handler(self, request):
        # The client's base URL carries ``/api/v3/onchain``; keep only the allowlisted path.
        path = request.url.path.split("/onchain/", 1)[-1]
        self.paths.append(path)
        params = request.url.params
        before_timestamp = int(params["before_timestamp"]) if "before_timestamp" in params else None
        override = self.overrides.get(path)
        if override is not None:
            self._calls[path] = self._calls.get(path, 0) + 1
            return override()  # type: ignore[operator]
        seen = self._calls.get(path, 0)
        self._calls[path] = seen + 1
        return json_response(self._body(path, before_timestamp, first_call=(seen == 0)))


def _client(conn, feeds: Feeds, **overrides):
    return make_client(conn, feeds.handler, clock=FakeClock(NOW), **overrides)


def _run(conn, feeds: Feeds, options: ObserveOptions, **client_kwargs):
    client = _client(conn, feeds, **client_kwargs)
    return run_observation(conn, CoinGeckoOnchain(client), options, now=NOW)


def _metrics(conn, mint: str) -> dict[tuple[str, str], object]:
    return {
        (row["metric"], row["horizon"]): row
        for row in conn.execute("SELECT * FROM metric WHERE mint = ?", (mint,))
    }


def _flags(conn, mint: str) -> set[str]:
    return {
        row["flag"]
        for row in conn.execute("SELECT flag FROM token_flag WHERE mint = ?", (mint,))
    }


def _candles(conn) -> int:
    return int(conn.execute("SELECT count(*) FROM candle").fetchone()[0])


# --------------------------------------------------------------------------- #
# happy path
# --------------------------------------------------------------------------- #
def test_happy_path_writes_ten_metrics_and_moves_the_token_to_observing(db):
    mint, _pool = add_token_with_pool(db, state="RESOLVED", launch_ts=LAUNCH)
    feeds = Feeds()
    result = _run(db, feeds, ObserveOptions(mints=(mint,)))

    assert result.outcome == "ok"
    assert result.exit_code == 0
    assert result.counters["tokens_observed"] == 1

    rows = _metrics(db, mint)
    assert set(rows) == {
        ("price_change", "1h"),
        ("price_change", "6h"),
        ("price_change", "24h"),
        ("price_change", "7d"),
        ("volume_decay", ""),
        ("inactivity_24h", ""),
        ("intraday_range", ""),
        ("volatility", ""),
        ("max_drawdown", ""),
        ("time_to_peak", ""),
    }
    for horizon in ("1h", "6h", "24h"):
        row = rows[("price_change", horizon)]
        assert row["status"] == "COMPUTED"
        assert row["series_scope"] == "token"
        assert row["bucket_ts"] == LAUNCH + int(horizon.rstrip("h")) * HOUR
    assert rows[("price_change", "1h")]["value"] == pytest.approx((1 + GROWTH) ** 2 - 1)
    assert rows[("price_change", "7d")]["status"] == "NOT_YET_ELAPSED"
    assert rows[("price_change", "7d")]["value"] is None
    assert rows[("volume_decay", "")]["status"] == "NOT_YET_ELAPSED"
    assert rows[("inactivity_24h", "")]["status"] == "COMPUTED"
    assert rows[("inactivity_24h", "")]["value"] == pytest.approx(0.0)
    assert rows[("inactivity_24h", "")]["series_scope"] == "pool"

    # P1 metrics come from the token series (no mismatch in this feed) and are closed-bucket
    # measurements, so the still-forming bucket can never move them.
    assert rows[("intraday_range", "")]["status"] == "COMPUTED"
    assert rows[("intraday_range", "")]["series_scope"] == "token"
    assert rows[("volatility", "")]["status"] == "COMPUTED"
    assert rows[("max_drawdown", "")]["value"] == pytest.approx(0.0)
    assert rows[("time_to_peak", "")]["value"] is not None

    token = db.execute("SELECT * FROM token WHERE mint = ?", (mint,)).fetchone()
    assert token["state"] == "OBSERVING"
    assert token["observation_count"] == 1
    assert token["first_observed_at"] == NOW
    assert token["last_observed_at"] == NOW


def test_happy_path_counts_every_status_for_the_report(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    result = _run(db, Feeds(), ObserveOptions(mints=(mint,)))

    statuses = result.counters["statuses"]
    assert statuses["price_change:1h"] == {"COMPUTED": 1}
    assert statuses["price_change:7d"] == {"NOT_YET_ELAPSED": 1}
    assert result.counters["metrics_written"] == 10
    assert result.counters["metrics_computed"] == 8

    report = result.to_report()
    assert report["run_id"] == result.run_id
    assert report["dry_run"] is False
    assert json.dumps(report)  # serializable, and never the key
    assert "cg-secret" not in json.dumps(report)


def test_rerun_is_idempotent_and_reuses_the_cache(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    feeds = Feeds()
    client = _client(db, feeds)
    api = CoinGeckoOnchain(client)

    first = run_observation(db, api, ObserveOptions(mints=(mint,)), now=NOW)
    candles_after_first = _candles(db)
    second = run_observation(db, api, ObserveOptions(mints=(mint,)), now=NOW)

    assert first.outcome == second.outcome == "ok"
    assert _candles(db) == candles_after_first
    assert second.counters["candles_inserted"] == 0
    assert second.counters["cache_hits"] == 3
    assert len(_metrics(db, mint)) == 10
    token = db.execute("SELECT observation_count FROM token WHERE mint = ?", (mint,)).fetchone()
    assert token["observation_count"] == 2


def test_closed_candle_is_never_rewritten(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    add_run(db)
    # A closed bucket, on both sides of the comparison, that disagrees with what is fetched.
    for scope, subject in (("token", mint), ("pool", _pool)):
        db.execute(
            "INSERT INTO candle (series_scope, subject, timeframe, bucket_ts, open, high, low,"
            " close, volume_usd, is_closed, retrieved_at, run_id)"
            " VALUES (?, ?, 'hour', ?, 5.0, 5.0, 5.0, 5.0, 100.0, 1, ?,"
            " 'observe-20261204T0230Z-abcd1234')",
            (scope, subject, LAUNCH, NOW - HOUR),
        )

    result = _run(db, Feeds(), ObserveOptions(mints=(mint,)))

    stored = db.execute(
        "SELECT close FROM candle WHERE series_scope = 'token' AND subject = ?"
        " AND timeframe = 'hour' AND bucket_ts = ?",
        (mint, LAUNCH),
    ).fetchone()
    assert stored["close"] == pytest.approx(5.0)
    assert result.counters["candles_immutable"] >= 1
    # The metric uses the stored entry, not the fetched one.
    assert _metrics(db, mint)[("price_change", "1h")]["value"] == pytest.approx(
        BASE * (1 + GROWTH) ** 2 / 5.0 - 1
    )


def test_an_open_bucket_is_refreshed_in_place(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    feeds = Feeds()
    _run(db, feeds, ObserveOptions(mints=(mint,)))

    stored = db.execute(
        "SELECT is_closed FROM candle WHERE series_scope = 'token' AND subject = ?"
        " AND bucket_ts = ?",
        (mint, NOW - (NOW % HOUR)),
    ).fetchone()
    assert stored["is_closed"] == 0


# --------------------------------------------------------------------------- #
# failure is a status, never a zero
# --------------------------------------------------------------------------- #
def test_failed_pool_series_is_unavailable_while_token_price_still_computes(db):
    mint, pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.overrides[pool_hour_path(pool)] = lambda: json_response({"error": "nope"}, 400)

    result = _run(db, feeds, ObserveOptions(mints=(mint,)))

    rows = _metrics(db, mint)
    assert rows[("price_change", "1h")]["status"] == "COMPUTED"
    assert rows[("inactivity_24h", "")]["status"] == "UNAVAILABLE"
    assert rows[("inactivity_24h", "")]["value"] is None
    assert rows[("volume_decay", "")]["status"] == "COMPUTED"
    assert result.outcome == "partial"
    assert result.exit_code == 3
    assert result.counters["series_failed"] == 1
    # A failed series never erases a number that was computed before.
    second = _run(db, Feeds(launch=MATURE), ObserveOptions(mints=(mint,)))
    assert second.outcome == "ok"
    assert _metrics(db, mint)[("inactivity_24h", "")]["status"] == "COMPUTED"


def test_a_computed_metric_is_never_downgraded_to_unavailable(db):
    mint, pool = add_token_with_pool(db, launch_ts=MATURE)
    _run(db, Feeds(launch=MATURE), ObserveOptions(mints=(mint,)))
    assert _metrics(db, mint)[("inactivity_24h", "")]["status"] == "COMPUTED"

    feeds = Feeds(launch=MATURE)
    feeds.overrides[pool_hour_path(pool)] = lambda: json_response({"error": "nope"}, 400)
    _run(db, feeds, ObserveOptions(mints=(mint,)))

    row = _metrics(db, mint)[("inactivity_24h", "")]
    assert row["status"] == "COMPUTED"
    assert row["value"] == pytest.approx(0.0)
    assert row["run_id"]  # still the run that measured it


def test_an_empty_series_is_unavailable_not_zero(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.overrides[token_hour_path(mint)] = lambda: json_response(
        {"data": {"id": "x", "type": "ohlcv_request_response", "attributes": {"ohlcv_list": []}}}
    )

    result = _run(db, feeds, ObserveOptions(mints=(mint,)))

    rows = _metrics(db, mint)
    assert rows[("price_change", "1h")]["status"] == "UNAVAILABLE"
    assert rows[("price_change", "1h")]["value"] is None
    assert rows[("price_change", "7d")]["status"] == "UNAVAILABLE"
    # The request itself succeeded (a 200 with no candles), so the token is still observed;
    # the absence is carried by the status, not by a failure counter.
    assert result.counters["series_failed"] == 0
    assert result.outcome == "ok"


def test_a_malformed_series_is_unavailable(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.overrides[token_hour_path(mint)] = lambda: json_response(
        {"data": {"attributes": {}}}
    )

    result = _run(db, feeds, ObserveOptions(mints=(mint,)))

    assert _metrics(db, mint)[("price_change", "1h")]["status"] == "UNAVAILABLE"
    assert result.counters["series_failed"] == 1
    assert result.outcome == "partial"


def test_an_unparsable_body_is_unavailable(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.overrides[token_hour_path(mint)] = lambda: text_response("<html>oops</html>", 200)

    result = _run(db, feeds, ObserveOptions(mints=(mint,)))

    assert _metrics(db, mint)[("price_change", "1h")]["status"] == "UNAVAILABLE"
    assert result.outcome == "partial"


def test_budget_exhaustion_stops_the_run_without_writing(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    result = _run(db, Feeds(), ObserveOptions(mints=(mint,)), hour_cap=0)

    assert result.outcome == "failed"
    assert result.exit_code == 1
    assert result.counters["budget_exhausted"] is True
    assert "budget exhausted" in (result.error or "")
    assert _candles(db) == 0
    assert _metrics(db, mint) == {}
    run = db.execute(
        "SELECT outcome, error FROM ingest_run WHERE run_id = ?", (result.run_id,)
    ).fetchone()
    assert run["outcome"] == "failed"
    assert "budget" in (run["error"] or "")


def test_dry_run_writes_nothing(db):
    mint, _pool = add_token_with_pool(db, state="RESOLVED", launch_ts=LAUNCH)
    result = _run(db, Feeds(), ObserveOptions(mints=(mint,), dry_run=True))

    assert result.dry_run is True
    assert result.exit_code == 0
    assert result.tokens[0].status == "dry_run"
    assert _candles(db) == 0
    assert _metrics(db, mint) == {}
    token = db.execute("SELECT * FROM token WHERE mint = ?", (mint,)).fetchone()
    assert token["state"] == "RESOLVED"
    assert token["observation_count"] == 0
    assert token["last_observed_at"] is None


# --------------------------------------------------------------------------- #
# §7.6 series agreement
# --------------------------------------------------------------------------- #
def test_series_mismatch_switches_price_to_the_pool_and_drops_confidence(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE, state="RESOLVED")
    result = _run(db, Feeds(launch=MATURE, pool_gap=0.02), ObserveOptions(mints=(mint,)))

    rows = _metrics(db, mint)
    for horizon in ("1h", "6h", "24h", "7d"):
        assert rows[("price_change", horizon)]["status"] == "COMPUTED"
        assert rows[("price_change", horizon)]["series_scope"] == "pool"
    assert "series_mismatch" in _flags(db, mint)
    assert result.counters["mismatch_tokens"] == 1
    assert result.counters["confidence_reduced"] == 1
    token = db.execute("SELECT identity_confidence FROM token WHERE mint = ?", (mint,)).fetchone()
    assert token["identity_confidence"] == "MEDIUM"


def test_a_short_pool_series_keeps_the_token_price_source():
    """P10: the mismatch stays flagged, but a two-hour pool does not replace a full token series."""
    from backend.engine.metrics import ObservedCandle
    from backend.jobs.observe import _compute

    start = LAUNCH - (LAUNCH % HOUR)
    token = [
        ObservedCandle(
            ts=start + index * HOUR,
            open=1e-6 * (1.01 ** index),
            high=1e-6 * (1.01 ** index),
            low=1e-6 * (1.01 ** index),
            close=1e-6 * (1.01 ** (index + 1)),
            volume_usd=100.0,
        )
        for index in range(24)
    ]
    pool = [
        ObservedCandle(
            ts=candle.ts,
            open=candle.open * 1.02,
            high=candle.high * 1.02,
            low=candle.low * 1.02,
            close=candle.close * 1.02,
            volume_usd=100.0,
        )
        for candle in token[:2]
    ]

    out = _compute(
        launch_ts=LAUNCH,
        now=LAUNCH + DAY,
        token_hour=token,
        pool_hour=pool,
        pool_day=[],
        token_hour_ok=True,
        pool_hour_ok=True,
        pool_day_ok=False,
        retrieved_token_hour=LAUNCH,
        retrieved_pool_hour=LAUNCH,
        retrieved_day=None,
    )

    assert out.mismatch is True
    assert out.compared == 2 and out.use_pool is False
    assert out.scopes[("price_change", "1h")] == "token"
    assert out.results[("price_change", "1h")].status == "COMPUTED"


def test_a_missing_token_bucket_falls_back_to_the_pool_for_that_metric():
    """P10: the coverage rule keeps the token series, but a metric it cannot compute uses the pool."""
    from backend.engine.metrics import ObservedCandle
    from backend.jobs.observe import _compute

    start = LAUNCH - (LAUNCH % HOUR)

    def candle(index: int, scale: float = 1.0) -> ObservedCandle:
        return ObservedCandle(
            ts=start + index * HOUR,
            open=1e-6 * (1.01 ** index) * scale,
            high=1e-6 * (1.01 ** index) * scale,
            low=1e-6 * (1.01 ** index) * scale,
            close=1e-6 * (1.01 ** (index + 1)) * scale,
            volume_usd=100.0,
        )

    # The token series is complete except for the bucket the 1h horizon reads.
    token = [candle(index) for index in range(24) if index != 1]
    pool = [candle(0, 1.02), candle(1, 1.02)]

    out = _compute(
        launch_ts=LAUNCH,
        now=LAUNCH + DAY,
        token_hour=token,
        pool_hour=pool,
        pool_day=[],
        token_hour_ok=True,
        pool_hour_ok=True,
        pool_day_ok=False,
        retrieved_token_hour=LAUNCH,
        retrieved_pool_hour=LAUNCH + HOUR,
        retrieved_day=None,
    )

    assert out.mismatch is True and out.use_pool is False
    assert out.results[("price_change", "1h")].status == "COMPUTED"
    assert out.scopes[("price_change", "1h")] == "pool"
    assert out.retrieved[("price_change", "1h")] == LAUNCH + HOUR
    # A horizon the token series can compute stays on the token series.
    assert out.results[("price_change", "6h")].status == "COMPUTED"
    assert out.scopes[("price_change", "6h")] == "token"


def test_small_series_difference_is_not_flagged(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    result = _run(db, Feeds(launch=MATURE, pool_gap=0.005), ObserveOptions(mints=(mint,)))

    assert "series_mismatch" not in _flags(db, mint)
    assert _metrics(db, mint)[("price_change", "1h")]["series_scope"] == "token"
    assert result.counters["mismatch_tokens"] == 0
    token = db.execute("SELECT identity_confidence FROM token WHERE mint = ?", (mint,)).fetchone()
    assert token["identity_confidence"] == "HIGH"


def test_partial_entry_bucket_is_flagged(db):
    launch = LAUNCH + 20 * 60  # 10:20:00, inside the 10:00 bucket
    mint, _pool = add_token_with_pool(db, launch_ts=launch)
    _run(db, Feeds(launch=launch), ObserveOptions(mints=(mint,)))

    assert "entry_partial_bucket" in _flags(db, mint)
    assert _metrics(db, mint)[("price_change", "1h")]["bucket_ts"] == LAUNCH + HOUR


def test_a_launch_on_the_hour_is_not_flagged_partial(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _run(db, Feeds(), ObserveOptions(mints=(mint,)))
    assert "entry_partial_bucket" not in _flags(db, mint)


# --------------------------------------------------------------------------- #
# eligibility and bounds
# --------------------------------------------------------------------------- #
def test_token_without_a_canonical_pool_is_not_eligible(db):
    mint = add_token(db, state="RESOLVED")
    result = _run(db, Feeds(), ObserveOptions(mints=(mint,)))

    assert result.tokens[0].status == "not_eligible"
    assert result.counters["tokens_not_eligible"] == 1
    assert result.counters["tokens_observed"] == 0
    assert result.exit_code == 0  # nothing failed; there was simply nothing to observe
    assert _candles(db) == 0


def test_unknown_mint_is_not_observed_and_makes_the_run_partial(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    result = _run(db, Feeds(), ObserveOptions(mints=(mint, MINT_B)))

    assert [t.status for t in result.tokens] == ["observed", "not_observed"]
    assert "not in the database" in (result.tokens[1].detail or "")
    assert result.outcome == "partial"
    assert result.exit_code == 3


def test_limit_bounds_the_work_list(db):
    for index in range(3):
        add_token_with_pool(
            db,
            mint=f"{MINT_B[:40]}{index}",
            pool=f"{POOL_B[:40]}{index}",
            launch_ts=LAUNCH - index * HOUR,
        )
    mints = select_work(db, ObserveOptions(limit=2), now=NOW)
    assert len(mints) == 2


def test_recently_observed_tokens_are_skipped_unless_named(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    db.execute("UPDATE token SET last_observed_at = ? WHERE mint = ?", (NOW - 60, mint))

    assert select_work(db, ObserveOptions(), now=NOW) == []
    assert select_work(db, ObserveOptions(mints=(mint,)), now=NOW) == [mint]


def test_only_the_three_allowlisted_series_are_requested(db):
    mint, pool = add_token_with_pool(db, launch_ts=LAUNCH)
    feeds = Feeds()
    _run(db, feeds, ObserveOptions(mints=(mint,)))

    assert set(feeds.paths) == {
        token_hour_path(mint),
        pool_hour_path(pool),
        pool_day_path(pool),
    }
    assert len(feeds.paths) == 3


def test_reserve_usd_current_is_not_read(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    db.execute("UPDATE pool SET reserve_usd_current = 9e15 WHERE mint = ?", (mint,))

    result = _run(db, Feeds(), ObserveOptions(mints=(mint,)))

    assert _metrics(db, mint)[("price_change", "1h")]["value"] == pytest.approx(
        (1 + GROWTH) ** 2 - 1
    )
    # AC14: no code path reads the current reserve. Docstrings may name it; code may not.
    tree = ast.parse(inspect.getsource(observe_module))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) not in docstrings:
            if isinstance(node.value, str):
                assert "reserve_usd_current" not in node.value
        if isinstance(node, ast.Attribute):
            assert node.attr != "reserve_usd_current"


def test_zero_volume_bucket_counts_as_inactivity(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    result = _run(
        db, Feeds(pool_zero_buckets=(3,)), ObserveOptions(mints=(mint,))
    )

    row = _metrics(db, mint)[("inactivity_24h", "")]
    assert row["status"] == "COMPUTED"
    assert row["value"] == pytest.approx(1 / 24)
    assert result.counters["statuses"]["inactivity_24h"] == {"COMPUTED": 1}


# --------------------------------------------------------------------------- #
# clocks and maturity
# --------------------------------------------------------------------------- #
def test_source_retrieval_and_computation_times_are_kept_apart(db):
    mint, _pool = add_token_with_pool(db, launch_ts=LAUNCH)
    _run(db, Feeds(), ObserveOptions(mints=(mint,)))

    row = _metrics(db, mint)[("price_change", "1h")]
    assert row["computed_at"] == NOW  # our clock, when the metric was calculated
    assert row["retrieved_at"] == NOW  # source clock, when the body was fetched
    assert row["bucket_ts"] == LAUNCH + HOUR  # source clock, which bucket the value refers to

    candle = db.execute(
        "SELECT retrieved_at FROM candle WHERE series_scope = 'token' AND subject = ?"
        " AND timeframe = 'hour' AND bucket_ts = ?",
        (mint, LAUNCH),
    ).fetchone()
    assert candle["retrieved_at"] == NOW


def test_7d_metric_is_computed_only_after_the_bucket_closes(db):
    young, _young_pool = add_token_with_pool(db, launch_ts=LAUNCH)
    mature, _mature_pool = add_token_with_pool(
        db, mint=MINT_B, pool=POOL_B, launch_ts=MATURE
    )

    _run(db, Feeds(), ObserveOptions(mints=(young,)))
    _run(db, Feeds(launch=MATURE), ObserveOptions(mints=(mature,)))

    young_row = _metrics(db, young)[("price_change", "7d")]
    assert young_row["status"] == "NOT_YET_ELAPSED"
    assert young_row["value"] is None and young_row["bucket_ts"] is None

    mature_row = _metrics(db, mature)[("price_change", "7d")]
    assert mature_row["status"] == "COMPUTED"
    assert mature_row["bucket_ts"] == MATURE + 7 * DAY
    assert mature_row["value"] is not None

# --------------------------------------------------------------------------- #
# Launch-window fixes: canonical change, exact entry, backward paging
# --------------------------------------------------------------------------- #
def test_old_token_with_new_canonical_and_no_pool_candles_is_due(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    db.execute(
        "UPDATE token SET last_observed_at = ?, updated_at = ? WHERE mint = ?",
        (NOW - 2 * DAY, NOW - DAY, mint),
    )
    assert select_work(db, ObserveOptions(), now=NOW) == [mint]


def test_old_token_with_pool_candles_and_no_change_is_not_due(db):
    old_launch = NOW - 40 * DAY
    mint, _pool = add_token_with_pool(db, launch_ts=old_launch)
    add_run(db)
    db.execute(
        "INSERT INTO candle (series_scope, subject, timeframe, bucket_ts, open, high, low,"
        " close, volume_usd, is_closed, retrieved_at, run_id)"
        " VALUES ('pool', ?, 'hour', ?, 1.0, 1.0, 1.0, 1.0, 1.0, 1, ?,"
        " 'observe-20261204T0230Z-abcd1234')",
        (_pool, old_launch, old_launch),
    )
    db.execute(
        "UPDATE token SET last_observed_at = ?, updated_at = ? WHERE mint = ?",
        (NOW - 2 * DAY, NOW - 2 * DAY, mint),
    )
    assert select_work(db, ObserveOptions(), now=NOW) == []


def test_missing_launch_hour_is_gap_not_a_later_entry(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.delay_hours = 2
    feeds.delay_days = 0
    _run(db, feeds, ObserveOptions(mints=(mint,), max_backward_pages=0))
    rows = _metrics(db, mint)
    assert rows[("price_change", "1h")]["status"] == "GAP"
    assert rows[("price_change", "1h")]["value"] is None
    assert rows[("intraday_range", "")]["status"] == "GAP"


def test_backward_probe_recovers_earlier_buckets(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.delay_hours = 2
    feeds.delay_days = 0
    _run(db, feeds, ObserveOptions(mints=(mint,)))
    rows = _metrics(db, mint)
    assert rows[("price_change", "1h")]["status"] == "COMPUTED"
    assert rows[("price_change", "1h")]["value"] == pytest.approx((1 + GROWTH) ** 2 - 1)


def test_backward_probe_limits_extra_calls(db):
    mint, _pool = add_token_with_pool(db, launch_ts=MATURE)
    feeds = Feeds(launch=MATURE)
    feeds.delay_hours = 1
    feeds.delay_days = 0
    result = _run(db, feeds, ObserveOptions(mints=(mint,), max_backward_pages=1))
    assert result.counters["api_calls"] == 5  # 3 base series + 2 probes (token hour, pool hour)
    assert _metrics(db, mint)[("price_change", "1h")]["status"] == "COMPUTED"
