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

from backend.api.deps import mint_lock, open_db, open_write_db
from backend.api.errors import ApiError
from backend.api.schemas import (
    STATUS_TEXT,
    Benchmark,
    BenchmarkSlot,
    BenchmarksResponse,
    CanonicalPool,
    CrossPoolBlock,
    DrawdownBlock,
    EntryPoint,
    Flag,
    FlowBlock,
    FlowReserve,
    FlowWindow,
    Freshness,
    HistoryCompleteness,
    HistoryReason,
    InactivityBlock,
    IntradayRangeBlock,
    Metric,
    MetricsResponse,
    OutcomesBlock,
    PoolBreakdown,
    PriceChangeBlock,
    Quartiles,
    ResolveResponse,
    RunInfo,
    TimeToPeakBlock,
    TokenDetailResponse,
    TokenIdentity,
    VolatilityBlock,
    VolumeDecayBlock,
)
from backend.db import repo
from backend.engine import cross_pool as cross_pool_engine
from backend.engine import outcomes as outcomes_engine
from backend.engine.cohorts import (
    COHORT_HORIZONS,
    MIN_7D_PEERS,
    MIN_PERCENTILE_PEERS,
    Observation,
)
from backend.engine.cohorts import age_bucket as bucket_for_age
from backend.engine.metrics import HOUR, PRICE_HORIZONS
from backend.jobs.ondemand import run_on_demand
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.endpoints import InvalidIdentifier, validate_identifier
from backend.sources.errors import SourceError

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


def _percent_plain(value: float) -> str:
    return f"{value * 100:,.1f}%"


def _percent_per_hour(value: float) -> str:
    # Kept short so a 32px tile value stays on one line; the note states "not annualised".
    return f"{value * 100:,.2f}%/h"


def _duration(seconds: float) -> str:
    """A seconds value as a short duration; ``time_to_peak`` is stored in seconds."""
    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    if total < HOUR:
        return f"{total // 60}m"
    hours, rest = divmod(total, HOUR)
    if hours < 24:
        return f"{hours}h {rest // 60:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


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


def _flow(conn: sqlite3.Connection, address: str) -> FlowBlock:
    """Forward trading flow and reserve change for one pool.

    The block is present even when nothing has been collected yet: an empty ``windows`` map and
    ``available=False`` is the honest answer, and the reader is told collection has not started
    rather than shown a zero. Values keep their own observation instant.
    """
    rows = repo.latest_flow(conn, address)
    coverage = repo.flow_coverage(conn, address)
    reserve_rows = repo.reserve_series(conn, address)

    windows: dict[str, FlowWindow] = {}
    observed_at: str | None = None
    for row in rows:
        buys, sells = row["buys"], row["sells"]
        share: float | None = None
        if buys is not None and sells is not None and (buys + sells) > 0:
            share = buys / (buys + sells)
        observed_at = iso(row["observed_ts"])
        windows[row["window"]] = FlowWindow(
            window=row["window"],
            observed_ts=int(row["observed_ts"]),
            observed_at=iso(row["observed_ts"]) or "",
            buys=buys,
            sells=sells,
            buyers=row["buyers"],
            sellers=row["sellers"],
            unique_traders=row["unique_traders"],
            buy_share=share,
            volume_usd=row["volume_usd"],
            fdv_usd=row["fdv_usd"],
            market_cap_usd=row["market_cap_usd"],
            base_price_usd=row["base_price_usd"],
            source=row["source"],
            retrieved_at=iso(row["retrieved_at"]),
        )

    reserve: FlowReserve | None = None
    if reserve_rows:
        first, last = reserve_rows[0], reserve_rows[-1]
        first_value = float(first["reserve_usd"])
        last_value = float(last["reserve_usd"])
        two = len(reserve_rows) >= 2
        reserve = FlowReserve(
            observations=len(reserve_rows),
            first_observed_at=iso(first["observed_ts"]),
            last_observed_at=iso(last["observed_ts"]),
            first_reserve_usd=first_value,
            last_reserve_usd=last_value,
            change_usd=(last_value - first_value) if two else None,
            change_ratio=(
                (last_value / first_value - 1.0) if two and first_value > 0 else None
            ),
        )

    return FlowBlock(
        pool_address=address,
        available=bool(windows or reserve),
        observed_at=observed_at,
        observations=int(coverage["observations"] or 0),
        first_observed_at=iso(coverage["first_observed_ts"]),
        last_observed_at=iso(coverage["last_observed_ts"]),
        windows=windows,
        reserve=reserve,
    )


def _cross_pool(conn: sqlite3.Connection, row: dict) -> CrossPoolBlock:
    """Aggregate every known pool of one mint at read time. Uses only stored P2 rows.

    The block is present even when nothing was collected: ``available=False`` and an empty
    ``windows`` map say collection has not started, rather than showing a zero.
    """
    coverage = repo.cross_pool_coverage(conn, row["mint"])
    rows = repo.cross_pool_flow(
        conn,
        row["mint"],
        bucket_seconds=cross_pool_engine.BUCKET_SECONDS,
        max_periods=cross_pool_engine.MAX_PERIODS,
    )
    block = cross_pool_engine.aggregate(
        rows,
        canonical_pool=row["canonical_pool"],
        pools_total=coverage["pools_total"],
        pools_with_observations=coverage["pools_with_observations"],
    )
    block["observed_at"] = iso(block["observed_at"])
    return CrossPoolBlock(**block)


def _outcomes(
    conn: sqlite3.Connection, row: dict, metric_rows: list[dict]
) -> OutcomesBlock:
    """Historical benchmarks for one token, from stored metrics only.

    The subject is left out of every cohort by the engine. A token that cannot be matched (no
    canonical pool, excluded, low identity confidence) gets one entry per metric with the reason
    and no numbers, instead of a comparison against an unlike group.
    """
    reason: str | None = None
    subject: dict | None = None
    pool_row = repo.pool(conn, row["canonical_pool"]) if row["canonical_pool"] else None

    if pool_row is None:
        reason = "no canonical pool is resolved, so no launch stage can be matched"
    elif row["state"] == "EXCLUDED":
        reason = "this token is excluded, so it is not scored"
    elif row["identity_confidence"] not in ("HIGH", "MEDIUM"):
        reason = "identity confidence is not HIGH or MEDIUM, so this token is not scored"
    else:
        subject = {
            "mint": row["mint"],
            "launch_day": row["launch_day"],
            "dex": pool_row["dex"],
            "quote_class": pool_row["quote_class"],
        }

    observations: dict[tuple[str, str], list[Observation]] = {}
    if subject is not None:
        for item in repo.outcome_observations(conn, row["launch_day"]):
            key = (item["metric"], item["horizon"])
            observations.setdefault(key, []).append(
                Observation(
                    mint=item["mint"],
                    launch_day=item["launch_day"],
                    dex=item["dex"],
                    quote_class=item["quote_class"],
                    status=item["status"],
                    value=item["value"],
                )
            )

    block = outcomes_engine.build_block(
        subject=subject,
        subject_rows=metric_rows,
        observations=observations,
        reason=reason,
    )
    return OutcomesBlock(**block)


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
                "Rigzy has not observed this mint yet. POST /api/tokens/{mint}/resolve "
                "runs on-demand discovery for a valid mint; a token that launched before "
                "the feed started may still be absent if the provider holds no pools for it."
            ),
            mint=mint,
        )
    return row


@router.post("/{mint}/resolve", response_model=ResolveResponse)
def resolve_token(request: Request, mint: str = Depends(valid_mint)) -> ResolveResponse:
    """On-demand discovery for a valid mint that is absent from the database.

    Registered on the read router, which carries ``Depends(open_db)``, so ``request.state.db``
    is a query-only connection. This handler never uses it: it opens a separate writable
    connection, takes the shared per-mint lock so two simultaneous lookups of the same mint
    collapse into one provider pass, and reuses the existing client and jobs unchanged
    (budget guard, rate limiter and ledger apply to every call).

    ``no_pools``/``no_eligible_pools`` return 200 with ``observed=False``: the lookup ran
    and honestly found nothing usable, so the page can say that instead of guessing.
    Budget and rate-limit outcomes are returned in the payload with HTTP 200, so a
    server-rendered page can show the reason without treating it as a page failure.
    The payload's own ``status`` field is the honest signal. A missing key is 503.
    """
    with mint_lock(mint):
        return _resolve_locked(request, mint)


def _resolve_locked(request: Request, mint: str) -> ResolveResponse:
    conn = _write_conn(request)
    try:
        client = CoinGeckoClient(ClientConfig.from_env(), conn)
    except SourceError as exc:
        _close_write_conn(conn)
        raise ApiError(
            status_code=503,
            code="PROVIDER_UNAVAILABLE",
            message=f"On-demand discovery is not configured: {exc}",
            mint=mint,
        ) from exc
    try:
        result = run_on_demand(conn, CoinGeckoOnchain(client), mint)
    finally:
        client.close()
    return _resolve_response(conn, result)


def _write_conn(request: Request) -> sqlite3.Connection:
    """The writable connection for this resolve request, opened once and closed after use.

    ``open_write_db`` is a generator dependency; the resolve handler drives it directly
    because the shared client must own the connection for the whole provider pass and
    close it before the client is closed.
    """
    generator = open_write_db(request)
    conn = next(generator)
    request.state.write_db_generator = generator  # closed by _resolve_response callers
    return conn


def _resolve_response(conn: sqlite3.Connection, result) -> ResolveResponse:
    """Map an OnDemandResult plus stored counts to the wire shape. Counts come from the
    database after the run, so candles and metrics are exactly what was persisted."""
    try:
        candles = {
            row["timeframe"]: int(row["n"])
            for row in conn.execute(
                "SELECT timeframe, COUNT(*) AS n FROM candle"
                " WHERE subject IN (?, ?) GROUP BY timeframe",
                (result.mint, result.canonical_pool or ""),
            ).fetchall()
        }
        metric_row = conn.execute(
            "SELECT"
            " COALESCE(SUM(status = 'COMPUTED'), 0) AS computed,"
            " COALESCE(SUM(status != 'COMPUTED'), 0) AS other"
            " FROM metric WHERE mint = ?",
            (result.mint,),
        ).fetchone()
        cohort_row = conn.execute(
            "SELECT COALESCE(SUM(status = 'COMPUTED'), 0) AS n FROM cohort_snapshot WHERE mint = ?",
            (result.mint,),
        ).fetchone()
        metrics_computed = int(metric_row["computed"]) if metric_row else 0
        metrics_unavailable = int(metric_row["other"]) if metric_row else 0
        cohorts_computed = int(cohort_row["n"]) if cohort_row else 0
    except sqlite3.Error:
        candles, metrics_computed, metrics_unavailable, cohorts_computed = {}, 0, 0, 0
    finally:
        _close_write_conn(conn)
    message = result.detail or ""
    if result.status == "resolved":
        message = message or "Token resolved and observed on demand."
    elif result.status == "resolved_incomplete":
        message = message or "Token resolved, but the pool list was incomplete."
    elif result.status == "no_pools":
        message = message or "The provider returned no pools for this mint."
    elif result.status == "no_eligible_pools":
        message = message or "Pools exist, but none can be selected as the canonical launch pool."
    insufficient = None
    if result.status in ("resolved", "resolved_incomplete") and metrics_unavailable:
        insufficient = (
            f"{metrics_unavailable} metric(s) could not be computed from the available "
            "history; each keeps its honest status (GAP, UNAVAILABLE or NOT_YET_ELAPSED)."
        )
    return ResolveResponse(
        mint=result.mint,
        status=result.status,
        observed=result.observed,
        message=message,
        provider_requests=result.provider_calls,
        canonical_pool=result.canonical_pool,
        pools_found=result.pools,
        candles_minute=0,
        candles_hourly=candles.get("hour", 0),
        candles_daily=candles.get("day", 0),
        metrics_computed=metrics_computed,
        metrics_unavailable=metrics_unavailable,
        cohorts_computed=cohorts_computed,
        insufficient_history_detail=insufficient,
        completed_at=iso(now_epoch()),
    )


def _close_write_conn(conn: sqlite3.Connection) -> None:
    """Close the writable connection opened by :func:`_write_conn`; errors are ignored
    because the connection is per-request and the response is already built."""
    try:
        conn.close()
    except sqlite3.Error:
        pass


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
        flow=_flow(conn, row["canonical_pool"]) if row["canonical_pool"] else None,
        cross_pool=_cross_pool(conn, row),
        outcomes=_outcomes(conn, row, rows),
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

    def _component_row(metric: str, name: str) -> dict | None:
        for item in components:
            if item["metric"] == metric and item["name"] == name:
                return item
        return None

    def _component_value(metric: str, name: str) -> float | None:
        row = _component_row(metric, name)
        return float(row["value"]) if row is not None else None

    def _component_at(metric: str, name: str) -> str | None:
        row = _component_row(metric, name)
        return iso(row["bucket_ts"]) if row is not None else None

    def _count(metric: str, name: str) -> int | None:
        value = _component_value(metric, name)
        return int(value) if value is not None else None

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
        intraday_range=IntradayRangeBlock(
            metric=_metric(_row(rows, "intraday_range"), unit="ratio", formatter=_percent_plain),
            entry=_component_value("intraday_range", "entry"),
            high=_component_value("intraday_range", "high"),
            low=_component_value("intraday_range", "low"),
            observed_buckets=_count("intraday_range", "observed_buckets"),
            expected_buckets=_count("intraday_range", "expected_buckets"),
        ),
        volatility=VolatilityBlock(
            metric=_metric(
                _row(rows, "volatility"), unit="ratio", formatter=_percent_per_hour
            ),
            returns=_count("volatility", "returns"),
            mean_return=_component_value("volatility", "mean_return"),
            observed_buckets=_count("volatility", "observed_buckets"),
            expected_buckets=_count("volatility", "expected_buckets"),
        ),
        max_drawdown=DrawdownBlock(
            metric=_metric(_row(rows, "max_drawdown"), unit="ratio", formatter=_percent_plain),
            peak=_component_value("max_drawdown", "peak"),
            trough=_component_value("max_drawdown", "trough"),
            peak_at=_component_at("max_drawdown", "peak"),
            trough_at=_component_at("max_drawdown", "trough"),
            observed_buckets=_count("max_drawdown", "observed_buckets"),
            expected_buckets=_count("max_drawdown", "expected_buckets"),
        ),
        time_to_peak=TimeToPeakBlock(
            metric=_metric(_row(rows, "time_to_peak"), unit="seconds", formatter=_duration),
            peak=_component_value("time_to_peak", "peak"),
            peak_at=_component_at("time_to_peak", "peak"),
            observed_buckets=_count("time_to_peak", "observed_buckets"),
            expected_buckets=_count("time_to_peak", "expected_buckets"),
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
