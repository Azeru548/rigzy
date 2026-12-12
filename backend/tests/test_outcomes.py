"""P4 — historical outcome benchmarking.

The ranking is tested as a pure function, then through the real API and real SQL: self-exclusion,
the 20-peer gate, exclusion of non-computed peers, no mixing of windows, stage widening, and the
difference between "this token has no value" and "there are too few comparable launches".
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db import repo
from backend.engine import outcomes
from backend.engine.cohorts import Observation
from backend.engine.outcomes import OUTCOME_SPECS, SPECS_BY_KEY, build_block, benchmark
from backend.tests.helpers import (
    LAUNCH_TS,
    MINT,
    add_metric,
    add_pool,
    add_run,
    add_token,
    add_token_with_pool,
)

DAY = 86400


def _obs(value: float | None, *, mint: str, status: str = "COMPUTED", day: str = "2026-12-04",
         dex: str = "pumpswap", quote: str = "SOL") -> Observation:
    return Observation(
        mint=mint,
        launch_day=day,
        dex=dex,
        quote_class=quote,
        status=status,
        value=value,
    )


def _peers(count: int, *, day: str = "2026-12-04", start: float = 1.0) -> list[Observation]:
    return [
        _obs(start + index, mint=f"peer{index:04d}", day=day) for index in range(count)
    ]


SUBJECT = {
    "mint": MINT,
    "launch_day": "2026-12-04",
    "dex": "pumpswap",
    "quote_class": "SOL",
}


def _price_1h() -> outcomes.OutcomeSpec:
    return SPECS_BY_KEY["price_1h"]


# --------------------------------------------------------------------------- #
# self-exclusion and the sample gate
# --------------------------------------------------------------------------- #
def test_subject_is_excluded_from_its_own_cohort() -> None:
    peers = _peers(3) + [_obs(999.0, mint=MINT)]

    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "COMPUTED", "value": 10.5},
        observations=peers,
    )

    assert entry["n_peers"] == 3
    assert entry["n_computed"] == 3
    assert entry["status"] == "INSUFFICIENT_SAMPLE"


def test_percentile_and_quartiles_at_twenty_peers() -> None:
    entry = benchmark(
        _price_1h(),
        subject=SUBJECT,
        subject_row={"status": "COMPUTED", "value": 10.5},
        observations=_peers(20),  # values 1..20
    )

    assert entry["status"] == "COMPUTED"
    assert entry["n_peers"] == 20
    assert entry["n_computed"] == 20
    assert entry["peers_required"] == 20
    assert entry["percentile"] == pytest.approx(0.5)
    assert entry["p25"] == pytest.approx(5.75)
    assert entry["p50"] == pytest.approx(10.5)
    assert entry["p75"] == pytest.approx(15.25)
    assert entry["min_value"] == pytest.approx(1.0)
    assert entry["max_value"] == pytest.approx(20.0)


def test_ties_are_counted_at_half_weight() -> None:
    peers = [_obs(10.0, mint=f"peer{index:04d}") for index in range(20)]
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "COMPUTED", "value": 10.0},
        observations=peers,
    )

    assert entry["percentile"] == pytest.approx(0.5)


def test_nineteen_peers_publish_no_percentile() -> None:
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "COMPUTED", "value": 5.0},
        observations=_peers(19),
    )

    assert entry["status"] == "INSUFFICIENT_SAMPLE"
    assert entry["percentile"] is None
    assert entry["p50"] is None
    assert entry["p25"] is None
    assert entry["n_computed"] == 19
    assert entry["peers_required"] == 20


def test_non_computed_peers_never_enter_the_distribution() -> None:
    peers = _peers(20) + [
        _obs(None, mint="gap1", status="GAP"),
        _obs(None, mint="young1", status="NOT_YET_ELAPSED"),
        _obs(None, mint="missing1", status="UNAVAILABLE"),
    ]
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "COMPUTED", "value": 10.5},
        observations=peers,
    )

    assert entry["n_peers"] == 23
    assert entry["n_computed"] == 20
    assert entry["percentile"] == pytest.approx(0.5)
    assert entry["excluded_by_status"] == {"GAP": 1, "NOT_YET_ELAPSED": 1, "UNAVAILABLE": 1}
    assert entry["peer_coverage"] == pytest.approx(20 / 23)


def test_a_gap_subject_is_unavailable_not_zero() -> None:
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "GAP", "value": None},
        observations=_peers(20),
    )

    assert entry["status"] == "UNAVAILABLE"
    assert entry["subject_status"] == "GAP"
    assert entry["value"] is None
    assert entry["percentile"] is None
    assert "GAP" in entry["coverage_note"]


def test_a_missing_subject_row_is_unavailable() -> None:
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row=None, observations=_peers(20)
    )

    assert entry["status"] == "UNAVAILABLE"
    assert entry["subject_status"] == "MISSING"
    assert entry["value"] is None


# --------------------------------------------------------------------------- #
# stage and window separation
# --------------------------------------------------------------------------- #
def test_widens_to_the_week_when_the_exact_day_is_thin() -> None:
    peers = _peers(19) + [
        _obs(100.0 + index, mint=f"week{index}", day="2026-12-02") for index in range(3)
    ]
    entry = benchmark(
        _price_1h(), subject=SUBJECT, subject_row={"status": "COMPUTED", "value": 10.5},
        observations=peers,
    )

    assert entry["level"] == "WEEK"
    assert entry["n_computed"] == 22
    assert entry["window_start"] == "2026-11-30"
    assert entry["window_end"] == "2026-12-06"


def test_observations_of_another_window_are_not_mixed_in() -> None:
    block = build_block(
        subject=SUBJECT,
        subject_rows=[
            {"metric": "price_change", "horizon": "1h", "status": "COMPUTED", "value": 0.1},
            {"metric": "price_change", "horizon": "24h", "status": "COMPUTED", "value": 0.9},
        ],
        observations={
            ("price_change", "1h"): _peers(20),
            ("price_change", "24h"): [
                _obs(500.0, mint=f"other{index:04d}") for index in range(2)
            ],
        },
    )
    entries = {entry["key"]: entry for entry in block["benchmarks"]}

    assert entries["price_1h"]["status"] == "COMPUTED"
    assert entries["price_24h"]["status"] == "INSUFFICIENT_SAMPLE"
    assert entries["price_24h"]["n_computed"] == 2
    # Every metric has its own entry, so no two windows are averaged or pooled.
    assert len(block["benchmarks"]) == len(OUTCOME_SPECS)


def test_non_price_metric_uses_its_own_window() -> None:
    spec = SPECS_BY_KEY["max_drawdown"]
    assert spec.metric == "max_drawdown" and spec.horizon == ""
    assert spec.cohort_horizon == "max_drawdown"
    assert spec.window_seconds == 7 * DAY


def test_a_token_without_a_canonical_pool_gets_a_reason() -> None:
    block = build_block(
        subject=None,
        subject_rows=[],
        observations={},
        reason="no canonical pool is resolved",
    )

    assert block["available"] is False
    assert len(block["benchmarks"]) == len(OUTCOME_SPECS)
    assert all(entry["status"] == "UNAVAILABLE" for entry in block["benchmarks"])
    assert all("no canonical pool" in entry["coverage_note"] for entry in block["benchmarks"])


# --------------------------------------------------------------------------- #
# SQL eligibility and API
# --------------------------------------------------------------------------- #
def _seed_peer(
    conn: sqlite3.Connection,
    mint: str,
    *,
    value: float,
    state: str = "OBSERVING",
    confidence: str = "HIGH",
    metric: str = "price_change",
    horizon: str = "1h",
    status: str = "COMPUTED",
) -> None:
    add_token(conn, mint, launch_ts=LAUNCH_TS, state=state, confidence=confidence)
    add_pool(conn, f"pool-{mint}", mint=mint, relation="canonical", dex="pumpswap")
    conn.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (f"pool-{mint}", mint))
    add_metric(
        conn,
        mint=mint,
        metric=metric,
        horizon=horizon,
        status=status,
        value=value if status == "COMPUTED" else None,
    )


def test_sql_excludes_excluded_and_low_confidence_tokens(db: sqlite3.Connection) -> None:
    _seed_peer(db, "good", value=1.0)
    _seed_peer(db, "excluded", value=2.0, state="EXCLUDED")
    _seed_peer(db, "low", value=3.0, confidence="LOW")

    rows = repo.outcome_observations(db)

    assert {row["mint"] for row in rows} == {"good"}


def test_sql_can_narrow_to_the_subject_launch_month(db: sqlite3.Connection) -> None:
    _seed_peer(db, "this-month", value=1.0)
    other_ts = int(datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc).timestamp())
    add_token(db, "last-month", launch_ts=other_ts)
    add_pool(db, "pool-last-month", mint="last-month", relation="canonical")
    db.execute(
        "UPDATE token SET canonical_pool = 'pool-last-month' WHERE mint = 'last-month'"
    )
    add_metric(db, mint="last-month", metric="price_change", horizon="1h", value=2.0)

    narrowed = repo.outcome_observations(db, "2026-12-04")
    everything = repo.outcome_observations(db)

    assert {row["mint"] for row in narrowed} == {"this-month"}
    assert {row["mint"] for row in everything} == {"this-month", "last-month"}


def test_sql_returns_only_the_eight_benchmarked_keys(db: sqlite3.Connection) -> None:
    _seed_peer(db, "price24", value=1.0, horizon="24h")
    _seed_peer(db, "drawdown", value=-0.2, metric="max_drawdown", horizon="")
    _seed_peer(db, "decay", value=0.5, metric="volume_decay", horizon="")

    keys = {(row["metric"], row["horizon"]) for row in repo.outcome_observations(db)}

    assert keys == {("price_change", "24h"), ("max_drawdown", "")}


@pytest.fixture
def client(file_db: sqlite3.Connection, tmp_path: Path):
    add_run(file_db)
    add_token_with_pool(file_db)
    add_metric(file_db, mint=MINT, metric="price_change", horizon="1h", value=10.5)
    for index in range(20):
        _seed_peer(file_db, f"peer{index:04d}", value=float(index + 1))
    app = create_app(tmp_path / "rigzy.db")
    with TestClient(app) as test_client:
        yield test_client, file_db


def test_api_serializes_a_computed_benchmark(client) -> None:
    test_client, _ = client

    body = test_client.get(f"/api/tokens/{MINT}").json()["outcomes"]

    assert body["available"] is True
    entry = next(item for item in body["benchmarks"] if item["key"] == "price_1h")
    assert entry["status"] == "COMPUTED"
    assert entry["value"] == pytest.approx(10.5)
    assert entry["percentile"] == pytest.approx(0.5)
    assert entry["p25"] == pytest.approx(5.75)
    assert entry["p50"] == pytest.approx(10.5)
    assert entry["p75"] == pytest.approx(15.25)
    assert entry["n_peers"] == 20
    assert entry["n_computed"] == 20
    assert entry["peers_required"] == 20
    assert entry["level"] == "EXACT"
    assert entry["window_start"] == entry["window_end"] == "2026-12-04"
    assert "not a forecast" in body["note"]


def test_api_reports_unavailable_metrics_without_numbers(client) -> None:
    test_client, _ = client

    body = test_client.get(f"/api/tokens/{MINT}").json()["outcomes"]
    entry = next(item for item in body["benchmarks"] if item["key"] == "max_drawdown")

    assert entry["status"] == "UNAVAILABLE"
    assert entry["value"] is None
    assert entry["percentile"] is None
    assert entry["n_peers"] == 0


def test_api_distinguishes_insufficient_peers_from_unavailable(client) -> None:
    test_client, conn = client
    # Make the subject's own 24h value exist, but leave it with no comparable peers.
    add_metric(conn, mint=MINT, metric="price_change", horizon="24h", value=0.4)

    body = test_client.get(f"/api/tokens/{MINT}").json()["outcomes"]
    entry = next(item for item in body["benchmarks"] if item["key"] == "price_24h")

    assert entry["status"] in ("INSUFFICIENT_SAMPLE", "ACCUMULATING")
    assert entry["value"] == pytest.approx(0.4)
    assert entry["percentile"] is None
    # The subject is not one of its own peers, so the cell has no comparable value.
    assert entry["n_computed"] == 0


def test_api_keeps_the_other_blocks(client) -> None:
    test_client, _ = client

    body = test_client.get(f"/api/tokens/{MINT}").json()

    assert body["token"]["mint"] == MINT
    assert "flow" in body and "cross_pool" in body


def test_api_low_confidence_token_is_not_scored(client) -> None:
    test_client, conn = client
    conn.execute(
        "UPDATE token SET identity_confidence = 'LOW' WHERE mint = ?", (MINT,)
    )

    body = test_client.get(f"/api/tokens/{MINT}").json()["outcomes"]

    assert body["available"] is False
    assert all(entry["status"] == "UNAVAILABLE" for entry in body["benchmarks"])
    assert "identity confidence" in body["benchmarks"][0]["coverage_note"]
