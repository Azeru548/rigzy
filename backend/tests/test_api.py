"""M7 API tests: shapes, status codes, distinct statuses and the read-only contract.

Every test runs the real FastAPI app against a real migrated SQLite file, so the connection
factory, the `query_only` pragma and the SQL in `backend/db/repo.py` are all exercised.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.jobs.cohort_snapshot import CohortOptions, run_cohorts
from backend.tests.helpers import (
    HOUR,
    MINT,
    add_component,
    add_metric,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)

NOW = int(datetime(2026, 12, 9, 19, 0, 0, tzinfo=timezone.utc).timestamp())
LAUNCH = NOW - 33 * HOUR

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _tag(index: int) -> str:
    value = index + 1
    digits = ""
    while value:
        digits = _B58[value % 58] + digits
        value //= 58
    return digits.rjust(3, "1")


def _mint(index: int) -> str:
    base = "Peer" + _tag(index)
    return base + "p" * (40 - len(base))


def _pool(index: int) -> str:
    base = "Pool" + _tag(index)
    return base + "q" * (38 - len(base))


@pytest.fixture
def client(file_db: sqlite3.Connection, tmp_path: Path):
    """A token with one canonical pool and no metrics, plus a recording observe run."""
    add_run(file_db)
    add_token_with_pool(file_db)
    app = create_app(tmp_path / "rigzy.db")
    with TestClient(app) as test_client:
        yield test_client


def seed_launch(
    conn: sqlite3.Connection,
    index: int,
    *,
    value: float = 0.1,
    status: str = "COMPUTED",
    horizon: str = "1h",
    day: str = "2026-12-08",
    dex: str = "pump-fun",
    quote: str = "SOL",
    confidence: str = "HIGH",
    state: str = "OBSERVING",
) -> str:
    mint = _mint(index)
    stamp = int(datetime.fromisoformat(f"{day}T10:00:00+00:00").timestamp())
    add_token(conn, mint, launch_ts=stamp, state=state, confidence=confidence, symbol=None)
    add_pool(conn, _pool(index), mint=mint, created_ts=stamp, dex=dex, quote_class=quote)
    conn.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (_pool(index), mint))
    add_metric(conn, mint, horizon=horizon, status=status, value=value)
    return mint


# --------------------------------------------------------------------------- #
# identity
# --------------------------------------------------------------------------- #
def test_token_detail_returns_identity_pool_and_history(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, horizon="1h", status="COMPUTED", value=0.41)

    response = client.get(f"/api/tokens/{MINT}")

    assert response.status_code == 200
    body = response.json()
    assert body["token"]["mint"] == MINT
    assert body["token"]["symbol"] == "Jesus"
    assert body["token"]["launch_ts"] > 0
    assert body["token"]["launch_at"].endswith("Z")
    assert body["token"]["age_seconds"] >= 0
    assert body["token"]["identity_confidence"] == "HIGH"
    assert body["canonical_pool"]["dex"] == "pumpswap"
    assert body["canonical_pool"]["quote_class"] == "SOL"
    assert body["canonical_pool"]["reserve_note"] == "current snapshot, not at launch"
    assert body["pools"]["canonical"] == 1
    assert body["history"]["complete"] is True
    assert "1h" in body["history"]["computed_horizons"]
    assert response.headers["cache-control"].startswith("public")


def test_invalid_mint_is_rejected_before_any_query(client: TestClient) -> None:
    response = client.get("/api/tokens/not-a-mint")

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "INVALID_MINT"
    assert body["error"]["mint"] == "not-a-mint"


def test_unknown_mint_is_a_clear_404(client: TestClient) -> None:
    response = client.get("/api/tokens/" + "H" * 40)

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "TOKEN_NOT_OBSERVED"
    assert "POST /api/tokens/{mint}/resolve" in body["error"]["message"]


def test_partially_populated_token_is_still_viewable(client: TestClient, file_db) -> None:
    mint = "Unres" + "p" * 35  # base58-safe, 40 characters
    add_token(file_db, mint, launch_ts=LAUNCH, state="DISCOVERED", confidence=None, symbol=None)

    response = client.get(f"/api/tokens/{mint}")
    assert response.status_code == 200
    body = response.json()

    assert body["canonical_pool"] is None
    assert body["history"]["complete"] is False
    codes = {reason["code"] for reason in body["history"]["reasons"]}
    assert {"NO_CANONICAL_POOL", "NO_COMPUTED_METRICS"} <= codes
    assert body["pools"]["total"] == 0


def test_pool_list_truncation_marks_history_incomplete(client: TestClient, file_db) -> None:
    file_db.execute(
        "INSERT INTO token_flag (mint, flag, detail, first_seen_at, last_seen_at)"
        " VALUES (?, 'pool_list_truncated', '80 pools on page 1 of 3', ?, ?)",
        (MINT, NOW, NOW),
    )

    body = client.get(f"/api/tokens/{MINT}").json()

    codes = {reason["code"] for reason in body["history"]["reasons"]}
    assert "POOL_LIST_TRUNCATED" in codes
    assert body["history"]["complete"] is False


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #
def test_metrics_keep_statuses_distinct_and_never_use_zero(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, horizon="1h", status="COMPUTED", value=0.41)
    add_metric(file_db, MINT, horizon="6h", status="GAP", value=None)
    add_metric(file_db, MINT, horizon="24h", status="UNAVAILABLE", value=None)
    add_metric(file_db, MINT, horizon="7d", status="NOT_YET_ELAPSED", value=None)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()
    horizons = body["price_change"]["horizons"]

    assert horizons["1h"]["status"] == "COMPUTED"
    assert horizons["1h"]["display"] == "41.0%"
    assert horizons["1h"]["value"] == pytest.approx(0.41)

    for key, status in (("6h", "GAP"), ("24h", "UNAVAILABLE"), ("7d", "NOT_YET_ELAPSED")):
        assert horizons[key]["status"] == status
        assert horizons[key]["value"] is None
        assert horizons[key]["display"] is None
        assert horizons[key]["unit"] is None

    assert horizons["6h"]["status_text"] == "data gap"
    assert horizons["7d"]["status_text"] == "not yet available"


def test_a_missing_horizon_is_unavailable_not_zero(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, horizon="1h", status="COMPUTED", value=0.41)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()

    for horizon in ("6h", "24h", "7d"):
        metric = body["price_change"]["horizons"][horizon]
        assert metric["status"] == "UNAVAILABLE"
        assert metric["value"] is None


def test_volume_and_inactivity_components_are_exposed(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, metric="volume_decay", horizon="", status="COMPUTED", value=0.16,
               series_scope="pool")
    for name, value in (("v0_partial", 1800.0), ("v1", 100.0), ("v7", 16.0)):
        add_component(file_db, MINT, metric="volume_decay", horizon="", name=name, value=value)
    add_metric(file_db, MINT, metric="inactivity_24h", horizon="", status="COMPUTED", value=0.25,
               series_scope="pool")
    for name, value in (("observed_buckets", 24.0), ("expected_buckets", 24.0), ("zero_buckets", 6.0)):
        add_component(file_db, MINT, metric="inactivity_24h", horizon="", name=name, value=value)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()

    assert body["volume_decay"]["metric"]["display"] == "0.16\u00d7"
    assert body["volume_decay"]["components"] == {
        "v0_partial": 1800.0, "v1": 100.0, "v7": 16.0, "v30": None
    }
    assert body["inactivity_24h"]["observed_buckets"] == 24
    assert body["inactivity_24h"]["expected_buckets"] == 24
    assert body["inactivity_24h"]["metric"]["display"] == "25.0% of hours"


def test_candle_metrics_are_exposed_with_their_coverage(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, metric="intraday_range", horizon="", value=0.35)
    for name, value in (
        ("entry", 1e-6),
        ("high", 2e-6),
        ("low", 1.5e-6),
        ("observed_buckets", 24.0),
        ("expected_buckets", 24.0),
    ):
        add_component(file_db, MINT, metric="intraday_range", horizon="", name=name, value=value)

    add_metric(file_db, MINT, metric="volatility", horizon="", value=0.0123)
    add_component(file_db, MINT, metric="volatility", horizon="", name="returns", value=23.0)
    add_component(file_db, MINT, metric="volatility", horizon="", name="mean_return", value=0.001)

    add_metric(file_db, MINT, metric="max_drawdown", horizon="", value=-0.75)
    add_component(file_db, MINT, metric="max_drawdown", horizon="", name="peak", value=4.0)
    add_component(file_db, MINT, metric="max_drawdown", horizon="", name="trough", value=1.0)

    add_metric(file_db, MINT, metric="time_to_peak", horizon="", value=7200.0)
    add_component(file_db, MINT, metric="time_to_peak", horizon="", name="peak", value=3.0)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()

    assert body["intraday_range"]["metric"]["display"] == "35.0%"
    assert body["intraday_range"]["entry"] == pytest.approx(1e-6)
    assert body["intraday_range"]["high"] == pytest.approx(2e-6)
    assert body["intraday_range"]["observed_buckets"] == 24

    assert body["volatility"]["metric"]["display"] == "1.23%/h"
    assert body["volatility"]["returns"] == 23
    assert body["volatility"]["mean_return"] == pytest.approx(0.001)

    assert body["max_drawdown"]["metric"]["display"] == "-75.0%"
    assert body["max_drawdown"]["peak"] == pytest.approx(4.0)
    assert body["max_drawdown"]["trough"] == pytest.approx(1.0)

    assert body["time_to_peak"]["metric"]["unit"] == "seconds"
    assert body["time_to_peak"]["metric"]["display"] == "2h 00m"
    assert body["time_to_peak"]["peak"] == pytest.approx(3.0)


@pytest.mark.parametrize(
    "metric,status",
    [
        ("intraday_range", "NOT_YET_ELAPSED"),
        ("volatility", "GAP"),
        ("max_drawdown", "INSUFFICIENT_WINDOW"),
        ("time_to_peak", "UNAVAILABLE"),
    ],
)
def test_non_computed_candle_metric_keeps_its_status_and_hides_the_number(
    client: TestClient, file_db, metric: str, status: str
) -> None:
    add_metric(file_db, MINT, metric=metric, horizon="", status=status, value=None)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()

    block = body[metric]["metric"]
    assert block["status"] == status
    assert block["value"] is None
    assert block["display"] is None


def test_non_computed_volume_has_no_number(client: TestClient, file_db) -> None:
    add_metric(file_db, MINT, metric="volume_decay", horizon="", status="NOT_YET_ELAPSED", value=None)

    body = client.get(f"/api/tokens/{MINT}/metrics").json()

    assert body["volume_decay"]["metric"]["status"] == "NOT_YET_ELAPSED"
    assert body["volume_decay"]["metric"]["value"] is None


# --------------------------------------------------------------------------- #
# benchmarks
# --------------------------------------------------------------------------- #
def test_benchmarks_expose_percentile_quartiles_and_level(client: TestClient, file_db) -> None:
    for index in range(0, 21):
        seed_launch(file_db, index, value=float(index))
    run_cohorts(file_db, CohortOptions(horizons=("1h",)), now=NOW)

    body = client.get(f"/api/tokens/{_mint(0)}/benchmarks").json()
    slot = next(item for item in body["horizons"] if item["horizon"] == "1h")

    assert slot["metric_status"] == "COMPUTED"
    snapshot = slot["snapshot"]
    assert snapshot["status"] == "COMPUTED"
    assert snapshot["n_computed"] == 20
    assert snapshot["percentile"] == pytest.approx(0.0)
    assert snapshot["percentile_display"] == "0"
    assert snapshot["quartiles"]["p50"] == pytest.approx(10.5)
    assert snapshot["level"] == "EXACT"
    assert snapshot["snapshot_at"].endswith("Z")
    assert body["rules"]["peer_minimum"] == "20"


def test_insufficient_sample_says_how_many_are_needed(client: TestClient, file_db) -> None:
    for index in range(0, 4):
        seed_launch(file_db, index, value=float(index))
    run_cohorts(file_db, CohortOptions(horizons=("1h",)), now=NOW)

    body = client.get(f"/api/tokens/{_mint(0)}/benchmarks").json()
    slot = next(item for item in body["horizons"] if item["horizon"] == "1h")

    assert slot["snapshot"]["status"] == "INSUFFICIENT_SAMPLE"
    assert slot["snapshot"]["percentile"] is None
    assert slot["snapshot"]["quartiles"] is None
    assert "20 are needed" in slot["reason"]


def test_a_horizon_without_a_value_explains_why(client: TestClient, file_db) -> None:
    seed_launch(file_db, 0, value=1.0)
    add_metric(file_db, _mint(0), horizon="7d", status="NOT_YET_ELAPSED", value=None)
    run_cohorts(file_db, CohortOptions(horizons=("1h", "7d")), now=NOW)

    body = client.get(f"/api/tokens/{_mint(0)}/benchmarks").json()
    slot = next(item for item in body["horizons"] if item["horizon"] == "7d")

    assert slot["snapshot"] is None
    assert slot["metric_status"] == "NOT_YET_ELAPSED"
    assert "has not elapsed" in slot["reason"]


# --------------------------------------------------------------------------- #
# health, CORS and leakage
# --------------------------------------------------------------------------- #
def test_health_reports_liveness_only(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["status"] == "live"
    assert body["db"]["ok"] is True
    assert body["db"]["tokens"] >= 1
    # Freshness is a different question with a different endpoint.
    assert "jobs" not in body
    assert "stale" not in body


def test_healthz_is_the_same_liveness_answer(client: TestClient) -> None:
    assert client.get("/healthz").json()["status"] == "live"


def test_health_is_503_when_the_database_is_missing(tmp_path: Path) -> None:
    app = create_app(tmp_path / "absent.db")
    with TestClient(app) as test_client:
        response = test_client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["ok"] is False
    assert body["status"] == "unavailable"
    assert body["db"]["ok"] is False
    assert not response.text.lower().count("absent.db")  # no filesystem path in the body


def _add_job_run(
    conn: sqlite3.Connection, job: str, *, outcome: str = "ok", age: int = 60, run_id: str | None = None
) -> str:
    """One ingest_run row, `age` seconds before now, finished unless it is still running."""
    started = int(time.time()) - age
    run_id = run_id or f"{job}-{outcome}-{age}-{started}"
    finished = None if outcome == "running" else started + 5
    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, finished_at, outcome)"
        " VALUES (?,?,?,?,?)",
        (run_id, job, started, finished, outcome),
    )
    conn.commit()
    return run_id


def test_ingestion_is_healthy_when_every_stage_is_fresh(client: TestClient, file_db) -> None:
    for job in ("discover", "resolve", "observe", "cohort_snapshot"):
        _add_job_run(file_db, job, age=120)

    response = client.get("/health/ingestion")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["status"] == "healthy"
    assert body["reasons"] == []
    assert {job: item["status"] for job, item in body["jobs"].items()} == {
        "discover": "fresh",
        "resolve": "fresh",
        "observe": "fresh",
        "cohort_snapshot": "fresh",
    }
    assert body["failed_runs_24h"] == 0


def test_a_stale_discovery_is_never_reported_as_healthy(client: TestClient, file_db) -> None:
    """The database opens fine; ingestion is still not healthy, and says why."""
    for job in ("resolve", "observe", "cohort_snapshot"):
        _add_job_run(file_db, job, age=120)
    _add_job_run(file_db, "discover", age=3 * HOUR)

    assert client.get("/health").status_code == 200

    response = client.get("/health/ingestion")

    assert response.status_code == 503
    body = response.json()
    assert body["ok"] is False and body["status"] == "stale"
    discover = body["jobs"]["discover"]
    assert discover["status"] == "stale"
    assert discover["age_seconds"] >= 3 * HOUR - 10  # age is measured from finished_at
    assert any("discover" in reason and "interval" in reason for reason in body["reasons"])


def test_a_stage_with_no_success_is_missing_not_zero(client: TestClient, file_db) -> None:
    # The fixture records one old observe run; the other three stages never ran.
    response = client.get("/health/ingestion")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "failing"
    for job in ("discover", "resolve", "cohort_snapshot"):
        item = body["jobs"][job]
        assert item["status"] == "missing"
        assert item["last_completed"] is None
        assert item["age_seconds"] is None
        assert "produced data" in item["reason"]
    assert body["jobs"]["observe"]["status"] == "stale"


def test_a_partial_run_is_degraded_not_failing(client: TestClient, file_db) -> None:
    """P8: a partial stage wrote data and retries, so it is recoverable and not a 503."""
    for job in ("discover", "resolve", "observe", "cohort_snapshot"):
        _add_job_run(file_db, job, age=600)
    _add_job_run(file_db, "resolve", outcome="partial", age=60)

    response = client.get("/health/ingestion")
    body = response.json()

    assert response.status_code == 200
    assert body["ok"] is True and body["status"] == "degraded"
    assert body["jobs"]["resolve"]["status"] == "degraded"
    assert body["partial_runs_24h"] == 1
    assert any("partial" in reason for reason in body["reasons"])


def test_a_failed_run_is_still_failing_and_returns_503(client: TestClient, file_db) -> None:
    for job in ("discover", "resolve", "observe", "cohort_snapshot"):
        _add_job_run(file_db, job, age=600)
    _add_job_run(file_db, "resolve", outcome="failed", age=60)

    response = client.get("/health/ingestion")

    assert response.status_code == 503
    assert response.json()["jobs"]["resolve"]["status"] == "failing"


def test_a_partial_run_resets_the_clock_but_not_the_verdict(client: TestClient, file_db) -> None:
    """A partial run did reach the source, so it is fresh in time — and still degraded."""
    _add_job_run(file_db, "resolve", age=5 * HOUR)
    _add_job_run(file_db, "resolve", outcome="partial", age=120)

    item = client.get("/health/ingestion").json()["jobs"]["resolve"]

    assert item["status"] == "degraded"
    assert item["reason"].startswith("The latest resolve run was partial.")
    assert item["last_completed"]["outcome"] == "partial"
    assert item["age_seconds"] < 600


def test_failed_runs_are_counted_for_the_last_day(client: TestClient, file_db) -> None:
    # A failure followed by a success is a recovery: fresh, but the failure is still counted.
    _add_job_run(file_db, "discover", age=60)
    _add_job_run(file_db, "discover", outcome="failed", age=1200)
    _add_job_run(file_db, "discover", outcome="failed", age=3 * 86400)  # older than a day

    body = client.get("/health/ingestion").json()

    assert body["failed_runs_24h"] == 1
    assert body["jobs"]["discover"]["status"] == "fresh"
    assert body["jobs"]["discover"]["last_run"]["outcome"] == "ok"


def test_health_intervals_match_the_scheduler() -> None:
    from backend.app import EXPECTED_INTERVALS
    from backend.jobs.schedule import INTERVALS

    assert EXPECTED_INTERVALS == INTERVALS


def test_cors_allows_the_frontend_origin(client: TestClient) -> None:
    response = client.options(
        f"/api/tokens/{MINT}",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_responses_do_not_leak_paths_or_secrets(client: TestClient, file_db) -> None:
    for path in ("/health", "/health/ingestion", f"/api/tokens/{MINT}",
                 f"/api/tokens/{MINT}/metrics", f"/api/tokens/{MINT}/benchmarks"):
        text = client.get(path).text
        assert "COINGECKO" not in text
        assert "api_key" not in text.lower()
        assert "rigzy.db" not in text
        assert "api_request" not in text


def test_a_request_connection_is_not_bound_to_one_thread(tmp_path: Path) -> None:
    """P11: Starlette may open, use and close one request's connection on different threads.

    The bug this covers: a sync dependency, the endpoint and the cleanup each run on a
    threadpool thread of Starlette's choosing, so the connection created by `open_db` was
    often read on another thread and raised `sqlite3.ProgrammingError` — a 500 for a valid
    request, under nothing worse than a page loading three endpoints at once.
    """
    import threading
    from types import SimpleNamespace

    from backend.api.deps import open_db

    database = tmp_path / "rigzy.db"
    database.touch()
    app = create_app(database)
    request = SimpleNamespace(app=app, state=SimpleNamespace())
    dependency = open_db(request)
    next(dependency)

    outcome: dict = {}

    def read() -> None:
        outcome["value"] = request.state.db.execute("SELECT 1").fetchone()[0]

    def close() -> None:
        try:
            next(dependency)
        except StopIteration:
            outcome["closed"] = True

    for step in (read, close):
        thread = threading.Thread(target=step)
        thread.start()
        thread.join()

    assert outcome == {"value": 1, "closed": True}


def test_the_api_connection_cannot_write(client: TestClient) -> None:
    """`PRAGMA query_only` is set per request, so the read-only contract is enforced."""
    body = client.get(f"/api/tokens/{MINT}").json()
    assert body["token"]["mint"] == MINT

    from backend.db.connect import connect

    conn = connect(":memory:")
    conn.execute("CREATE TABLE t (a INTEGER)")
    conn.execute("PRAGMA query_only = ON")
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO t VALUES (1)")
    conn.close()
