"""Read-model repository: the new metric rows and their components come back intact.

`repo.py` never formats or filters by metric name, so this file is the guard that the P1 rows
travel from `metric`/`metric_component` to the API layer without a name list anywhere in between.
"""

from __future__ import annotations

import sqlite3

from backend.db import repo
from backend.tests.helpers import (
    LAUNCH_HOUR,
    MINT,
    add_component,
    add_metric,
    add_token,
)


def test_metrics_returns_every_candle_metric_row(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="intraday_range", horizon="", value=0.35)
    add_metric(db, metric="volatility", horizon="", value=0.0123)
    add_metric(db, metric="max_drawdown", horizon="", value=-0.75)
    add_metric(db, metric="time_to_peak", horizon="", value=7200.0)

    rows = repo.metrics(db, MINT)
    by_metric = {row["metric"]: row for row in rows}

    assert set(by_metric) == {"intraday_range", "volatility", "max_drawdown", "time_to_peak"}
    assert by_metric["max_drawdown"]["value"] == -0.75
    assert by_metric["time_to_peak"]["value"] == 7200.0
    assert all(row["horizon"] == "" for row in rows)
    assert all(row["status"] == "COMPUTED" for row in rows)


def test_components_keep_their_bucket_timestamps(db: sqlite3.Connection) -> None:
    add_token(db)
    add_metric(db, metric="max_drawdown", horizon="", value=-0.75)
    add_component(
        db, metric="max_drawdown", horizon="", name="peak", value=4.0, bucket_ts=LAUNCH_HOUR
    )
    add_component(
        db,
        metric="max_drawdown",
        horizon="",
        name="trough",
        value=1.0,
        bucket_ts=LAUNCH_HOUR + 5 * 3600,
    )

    rows = {(row["metric"], row["name"]): row for row in repo.components(db, MINT)}

    assert rows[("max_drawdown", "peak")]["bucket_ts"] == LAUNCH_HOUR
    assert rows[("max_drawdown", "trough")]["bucket_ts"] == LAUNCH_HOUR + 5 * 3600
    assert rows[("max_drawdown", "trough")]["value"] == 1.0
