"""Read-only token routes (M7): identity, metrics and cohort benchmarks.

Nothing here computes a metric or a percentile. The routes read what M5 and M6 persisted and
translate statuses into text; a status is never replaced by a number, and a number is never
invented when a status says otherwise.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request

from backend.api.deps import open_db
from backend.api.errors import ApiError
from backend.api.schemas import (
    STATUS_TEXT,
    Benchmark,
    BenchmarkSlot,
    BenchmarksResponse,
    CanonicalPool,
    EntryPoint,
    Flag,
    Freshness,
    HistoryCompleteness,
    HistoryReason,
    InactivityBlock,
    Metric,
    MetricsResponse,
    PoolBreakdown,
    PriceChangeBlock,
    Quartiles,
    RunInfo,
    TokenDetailResponse,
    TokenIdentity,
    VolumeDecayBlock,
)
from backend.db import repo
from backend.engine.cohorts import COHORT_HORIZONS, MIN_7D_PEERS, MIN_PERCENTILE_PEERS
from backend.engine.cohorts import age_bucket as bucket_for_age
from backend.engine.metrics import PRICE_HORIZONS
from backend.sources.endpoints import InvalidIdentifier, validate_identifier

router = APIRouter(prefix="/api/tokens", tags=["tokens"], dependencies=[Depends(open_db)])

HORIZONS = tuple(label for label, _ in PRICE_HORIZONS)

#: Statuses that mean "the history has a hole", not "the launch was quiet".
_HOLE_STATUSES = ("GAP", "UNAVAILABLE")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def now_epoch() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _percent(value: float) -> str:
    return f"{value * 100:,.1f}%"


def _ratio(value: float) -> str:
    return f"{value:.2f}\u00d7"


def _row(rows: list[dict], metric: str, horizon: str = "") -> dict | None:
    for row in rows:
        if row["metric"] == metric and row["horizon"] == horizon:
            return row
    return None


def _metric(row: dict | None, *, unit: str, formatter) -> Metric:
    """One stored metric row as the wire object. A non-computed row keeps ``value = null``."""
    if row is None:
        return Metric(status="UNAVAILABLE", status_text=STATUS_TEXT["UNAVAILABLE"], note="no observation recorded")
    status = row["status"]
    computed = status == "COMPUTED" and row["value"] is not None
    return Metric(
        status=status,
        status_text=STATUS_TEXT.get(status, status),
        value=float(row["value"]) if computed else None,
        unit=unit if computed else None,
        display=formatter(float(row["value"])) if computed else None,
        series_scope=row["series_scope"],
        bucket_ts=row["bucket_ts"],
        bucket_at=iso(row["bucket_ts"]),
        retrieved_at=iso(row["retrieved_at"]),
        computed_at=iso(row["computed_at"]),
        note=row["note"],
    )


def _run_info(runs: list[dict], job: str) -> RunInfo | None:
    for row in runs:
        if row["job"] != job:
            continue
        finished = row["finished_at"]
        return RunInfo(
            run_id=row["run_id"],
            outcome=row["outcome"],
            finished_at=iso(finished),
            age_seconds=(now_epoch() - int(finished)) if finished else None,
        )
    return None


def _freshness(token: dict, runs: list[dict]) -> Freshness:
    return Freshness(
        last_observed_at=iso(token["last_observed_at"]),
        last_observe=_run_info(runs, "observe"),
    )


def valid_mint(mint: str) -> str:
    """Path parameter guard: 422 for anything that is not a base58 Solana mint."""
    try:
        return validate_identifier(mint, "mint")
    except InvalidIdentifier as exc:
        raise ApiError(
            status_code=422,
            code="INVALID_MINT",
            message="A Solana mint is 32 to 44 base58 characters.",
            mint=mint,
        ) from exc


def _require_token(conn: sqlite3.Connection, mint: str) -> dict:
    row = repo.token(conn, mint)
    if row is None:
        raise ApiError(
            status_code=404,
            code="TOKEN_NOT_OBSERVED",
            message=(
                "Rigzy sees launches from its own discovery feed; this mint was not observed. "
                "A token that launched before the feed started may be absent."
            ),
            mint=mint,
        )
    return row


# --------------------------------------------------------------------------- #
# GET /api/tokens/{mint}
# --------------------------------------------------------------------------- #
@router.get("/{mint}", response_model=TokenDetailResponse)
def token_detail(request: Request, mint: str = Depends(valid_mint)) -> TokenDetailResponse:
    conn: sqlite3.Connection = request.state.db
    row = _require_token(conn, mint)
    rows = repo.metrics(conn, mint)
    runs = repo.latest_runs(conn)
    counts = repo.pool_counts(conn, mint)

    pool = None
    if row["canonical_pool"]:
        pool_row = repo.pool(conn, row["canonical_pool"])
        if pool_row is not None:
            pool = CanonicalPool(
                address=pool_row["address"],
                dex=pool_row["dex"],
                quote_class=pool_row["quote_class"],
                quote_symbol=pool_row["quote_symbol"],
                created_ts=int(pool_row["created_ts"]),
                created_at=iso(pool_row["created_ts"]),
                reserve_usd_current=pool_row["reserve_usd_current"],
                reserve_usd_at=iso(pool_row["reserve_usd_at"]),
            )

    flags = [
        Flag(
            flag=item["flag"],
            detail=item["detail"],
            first_seen_at=iso(item["first_seen_at"]),
            last_seen_at=iso(item["last_seen_at"]),
        )
        for item in repo.flags(conn, mint)
    ]

    computed = [
        h for h in HORIZONS
        if (m := _row(rows, "price_change", h)) is not None and m["status"] == "COMPUTED"
    ]
    holes = [
        h for h in HORIZONS
        if (m := _row(rows, "price_change", h)) is not None and m["status"] in _HOLE_STATUSES
    ]

    reasons: list[HistoryReason] = []
    if pool is None:
        reasons.append(
            HistoryReason(code="NO_CANONICAL_POOL", detail="No launch pool was resolved for this mint.")
        )
    if any(flag.flag == "pool_list_truncated" for flag in flags):
        reasons.append(
            HistoryReason(
                code="POOL_LIST_TRUNCATED",
                detail="The pool list was paged and truncated, so a sibling pool may be unseen.",
            )
        )
    if not computed:
        reasons.append(
            HistoryReason(code="NO_COMPUTED_METRICS", detail="No price metric could be computed yet.")
        )
    if holes:
        reasons.append(
            HistoryReason(
                code="METRIC_GAPS",
                detail="No candle for the target bucket at: " + ", ".join(holes) + ".",
            )
        )

    age = max(0, now_epoch() - int(row["launch_ts"]))
    return TokenDetailResponse(
        token=TokenIdentity(
            mint=row["mint"],
            symbol=row["symbol"],
            name=row["name"],
            launch_ts=int(row["launch_ts"]),
            launch_at=iso(row["launch_ts"]),
            launch_day=row["launch_day"],
            age_seconds=age,
            age_bucket=bucket_for_age(age),
            state=row["state"],
            identity_confidence=row["identity_confidence"],
            observation_count=int(row["observation_count"]),
            last_observed_at=iso(row["last_observed_at"]),
            flags=flags,
        ),
        canonical_pool=pool,
        pools=PoolBreakdown(
            canonical=counts.get("canonical", 0),
            sibling=counts.get("sibling", 0),
            expansion=counts.get("expansion", 0),
            excluded=counts.get("excluded", 0),
            unknown=counts.get("unknown", 0),
            total=sum(counts.values()),
        ),
        history=HistoryCompleteness(
            complete=not reasons,
            reasons=reasons,
            computed_horizons=computed,
            missing_horizons=[
                h for h in HORIZONS
                if (m := _row(rows, "price_change", h)) is None
                or m["status"] != "COMPUTED"
            ],
        ),
        freshness=_freshness(row, runs),
    )


# --------------------------------------------------------------------------- #
# GET /api/tokens/{mint}/metrics
# --------------------------------------------------------------------------- #
@router.get("/{mint}/metrics", response_model=MetricsResponse)
def token_metrics(request: Request, mint: str = Depends(valid_mint)) -> MetricsResponse:
    conn: sqlite3.Connection = request.state.db
    token = _require_token(conn, mint)
    rows = repo.metrics(conn, mint)
    components = repo.components(conn, mint)
    runs = repo.latest_runs(conn)

    entry_row = None
    for item in components:
        if item["metric"] == "price_change" and item["horizon"] == "1h" and item["name"] == "entry":
            entry_row = item
    entry = (
        EntryPoint(
            value=float(entry_row["value"]),
            bucket_ts=entry_row["bucket_ts"],
            bucket_at=iso(entry_row["bucket_ts"]),
        )
        if entry_row is not None
        else None
    )

    price = {
        horizon: _metric(_row(rows, "price_change", horizon), unit="ratio", formatter=_percent)
        for horizon in HORIZONS
    }

    stored = {
        (item["metric"], item["name"]): float(item["value"]) for item in components
    }
    volume = {name: stored.get(("volume_decay", name)) for name in ("v0_partial", "v1", "v7", "v30")}

    def _component(metric: str, name: str) -> int | None:
        for item in components:
            if item["metric"] == metric and item["name"] == name:
                return int(item["value"])
        return None

    computed_times = [row["computed_at"] for row in rows if row["computed_at"] is not None]
    return MetricsResponse(
        mint=mint,
        price_change=PriceChangeBlock(entry=entry, horizons=price),
        volume_decay=VolumeDecayBlock(
            metric=_metric(_row(rows, "volume_decay"), unit="ratio", formatter=_ratio),
            components=volume,
        ),
        inactivity_24h=InactivityBlock(
            metric=_metric(
                _row(rows, "inactivity_24h"),
                unit="ratio",
                formatter=lambda value: f"{value * 100:,.1f}% of hours",
            ),
            observed_buckets=_component("inactivity_24h", "observed_buckets"),
            expected_buckets=_component("inactivity_24h", "expected_buckets"),
            zero_buckets=_component("inactivity_24h", "zero_buckets"),
        ),
        freshness=_freshness(token, runs),
        computed_at=iso(max(computed_times)) if computed_times else None,
    )


# --------------------------------------------------------------------------- #
# GET /api/tokens/{mint}/benchmarks
# --------------------------------------------------------------------------- #
def _benchmark(row: dict) -> Benchmark:
    computed = row["status"] == "COMPUTED"
    return Benchmark(
        status=row["status"],
        percentile=row["percentile"],
        percentile_display=(
            f"{round(float(row['percentile']) * 100)}" if row["percentile"] is not None else None
        ),
        n_peers=int(row["n_peers"]),
        n_computed=int(row["n_computed"]),
        peers_required=int(row["peers_required"]),
        level=row["level"],
        cell_key=row["cell_key"],
        window_start=row["window_start"],
        window_end=row["window_end"],
        subject_value=float(row["value"]) if row["value"] is not None else None,
        subject_display=_percent(float(row["value"])) if row["value"] is not None else None,
        quartiles=(
            Quartiles(
                p25=row["p25"],
                p50=row["p50"],
                p75=row["p75"],
                p90=row["p90"],
                min=row["min_value"],
                max=row["max_value"],
            )
            if computed
            else None
        ),
        excluded_by_status=(
            json.loads(row["excluded_by_status"]) if row["excluded_by_status"] else {}
        ),
        age_bucket=row["age_bucket"],
        snapshot_at=iso(row["snapshot_at"]) or "",
        computed_at=iso(row["computed_at"]),
    )


@router.get("/{mint}/benchmarks", response_model=BenchmarksResponse)
def token_benchmarks(request: Request, mint: str = Depends(valid_mint)) -> BenchmarksResponse:
    conn: sqlite3.Connection = request.state.db
    token = _require_token(conn, mint)
    rows = repo.metrics(conn, mint)
    snapshots = {row["horizon"]: row for row in repo.snapshots(conn, mint)}

    slots: list[BenchmarkSlot] = []
    newest: int | None = None
    for horizon in COHORT_HORIZONS:
        metric = _row(rows, "price_change", horizon)
        metric_status = metric["status"] if metric is not None else "MISSING"
        snapshot_row = snapshots.get(horizon)

        reason: str | None = None
        if metric_status == "NOT_YET_ELAPSED":
            reason = f"The {horizon} window has not elapsed yet, so there is nothing to compare."
        elif metric_status == "GAP":
            reason = "The candle for this horizon is missing, so there is no value to rank."
        elif metric_status == "UNAVAILABLE":
            reason = "The source series is unavailable, so there is no value to rank."
        elif metric_status == "INSUFFICIENT_WINDOW":
            reason = "Too few hourly buckets exist in the window to measure this horizon."
        elif metric_status in ("UNDEFINED_BASIS", "NOT_COMPUTABLE_NO_DAY1_VOLUME"):
            reason = "The metric is not computable for this launch."
        elif metric_status == "MISSING":
            reason = "No observation for this horizon yet."
        elif snapshot_row is None:
            reason = "No cohort snapshot has been generated for this token yet."

        if snapshot_row is not None:
            newest = max(newest or 0, int(snapshot_row["snapshot_at"]))

        if snapshot_row is not None and metric_status == "COMPUTED":
            benchmark = _benchmark(snapshot_row)
            if benchmark.status == "INSUFFICIENT_SAMPLE":
                reason = (
                    f"Only {benchmark.n_computed} comparable launches; "
                    f"{benchmark.peers_required} are needed."
                )
            elif benchmark.status == "ACCUMULATING":
                reason = (
                    f"Accumulating: {benchmark.n_computed} of "
                    f"{benchmark.peers_required} comparable launches."
                )
        else:
            benchmark = None

        slots.append(
            BenchmarkSlot(
                horizon=horizon,
                metric_status=metric_status,
                snapshot=benchmark,
                reason=reason,
            )
        )

    return BenchmarksResponse(
        mint=token["mint"],
        snapshot_at=iso(newest) if newest else None,
        horizons=slots,
        rules={
            "peer_minimum": str(MIN_PERCENTILE_PEERS),
            "seven_day_minimum": str(MIN_7D_PEERS),
            "percentile": "(peers below + 0.5 x peers equal) / peer count",
            "levels": "EXACT, then drop DEX, then drop quote class, then the launch week, then the month",
            "liquidity": "initial liquidity is not a matching key; no historical reserve series exists",
        },
    )
