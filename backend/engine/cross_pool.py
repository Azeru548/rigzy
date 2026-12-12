"""P3 — cross-pool activity, aggregated at read time.

A token can trade through several pools. P2 stores the feed's rolling windows per pool; this
module combines them **without** losing the launch pool, and without a second stored truth.

Four rules shape the arithmetic:

* **One window at a time.** ``m5``…``h24`` are different rolling periods. They are never added
  together; every total belongs to exactly one window.
* **Compatible timestamps only.** Feed bodies fetched seconds apart describe slightly different
  instants. Rows are grouped into fixed periods (15 minutes by default) and a pool contributes
  **once** per period, with its newest row. A period total is a real total for that period.
* **A missing value stays missing.** A window total is ``None`` unless every observed pool in the
  period reported that value. The missing count says why. Nothing is filled with zero.
* **Coverage is explicit.** ``pools_observed`` is compared with ``pools_total``; ``complete`` is
  false when a pool of the token has no observation, so a reader never sees a partial sum pre-
  sented as token-wide activity.

Read-time aggregation is deliberate: the source rows are already indexed by pool and a token has
few pools, so no rollup table, migration or job is needed.
"""

from __future__ import annotations

#: Width of one compatible observation period. One discovery page and one resolve are seconds
#: apart, so 15 minutes keeps a whole run in one period while still separating runs.
BUCKET_SECONDS = 900

#: Newest periods kept per window; bounds the API read.
MAX_PERIODS = 6

#: Widest first: the 24-hour window is the headline a reader expects.
WINDOW_ORDER: tuple[str, ...] = ("h24", "h6", "h1", "m30", "m15", "m5")


def period_start(observed_ts: int, bucket_seconds: int = BUCKET_SECONDS) -> int:
    """The fixed period an observation belongs to (UTC epoch floor)."""
    return (int(observed_ts) // int(bucket_seconds)) * int(bucket_seconds)


def _total(rows: list[dict], field: str) -> tuple[float | None, int]:
    """Sum a field only when every row has it. Returns ``(value_or_None, missing_count)``."""
    if not rows:
        return None, 0
    missing = sum(1 for row in rows if row.get(field) is None)
    if missing:
        return None, missing
    return sum(float(row[field]) for row in rows), 0


def _share(part: float | None, whole: float | None) -> float | None:
    if part is None or whole is None or whole <= 0:
        return None
    return part / whole


def _buy_share(buys: int | None, sells: int | None) -> float | None:
    if buys is None or sells is None or buys + sells <= 0:
        return None
    return buys / (buys + sells)


def _window_totals(rows: list[dict]) -> dict:
    volume, missing_volume = _total(rows, "volume_usd")
    buys_value, missing_buys = _total(rows, "buys")
    sells_value, missing_sells = _total(rows, "sells")
    buys = int(buys_value) if buys_value is not None else None
    sells = int(sells_value) if sells_value is not None else None
    return {
        "volume_usd": volume,
        "buys": buys,
        "sells": sells,
        "buy_share": _buy_share(buys, sells),
        "pools_missing_volume": missing_volume,
        "missing_counters": max(missing_buys, missing_sells),
    }


def aggregate(
    rows: list[dict],
    *,
    canonical_pool: str | None,
    pools_total: int,
    pools_with_observations: int,
    bucket_seconds: int = BUCKET_SECONDS,
    max_periods: int = MAX_PERIODS,
    max_pools: int = 12,
) -> dict:
    """Turn flow rows of one mint into the cross-pool block.

    Each row needs ``window``, ``pool_address``, ``observed_ts``, ``volume_usd``, ``buys``,
    ``sells``, ``dex`` and ``relation``. Rows may already be deduped; a duplicate is dropped here
    too, keeping the newest ``observed_ts`` per ``(window, pool, period)``, so a caller cannot
    double-count a pool by mistake.
    """
    grouped: dict[str, dict[int, dict[str, dict]]] = {}
    newest_observed = 0

    for row in rows:
        window = row.get("window")
        address = row.get("pool_address")
        observed_ts = row.get("observed_ts")
        if window is None or address is None or observed_ts is None:
            continue
        observed_ts = int(observed_ts)
        newest_observed = max(newest_observed, observed_ts)
        bucket = period_start(observed_ts, bucket_seconds)
        pools = grouped.setdefault(window, {}).setdefault(bucket, {})
        current = pools.get(address)
        if current is None or int(current["observed_ts"]) < observed_ts:
            pools[address] = dict(row, bucket_ts=bucket)

    windows: dict[str, dict] = {}
    for window in [w for w in WINDOW_ORDER if w in grouped] + [
        w for w in grouped if w not in WINDOW_ORDER
    ]:
        periods = sorted(grouped[window], reverse=True)[: max(0, int(max_periods))]
        if not periods:
            continue
        windows[window] = _window(
            window,
            {bucket: list(grouped[window][bucket].values()) for bucket in periods},
            canonical_pool=canonical_pool,
            pools_total=int(pools_total),
            bucket_seconds=bucket_seconds,
            max_pools=max_pools,
        )

    return {
        "available": bool(windows),
        "canonical_pool": canonical_pool,
        "pools_total": int(pools_total),
        "pools_with_observations": int(pools_with_observations),
        "observed_at": newest_observed or None,
        "period_seconds": int(bucket_seconds),
        "windows": windows,
        "note": (
            "totals across the known pools of this mint, one rolling window at a time, in a "
            "fixed observation period; no value exists before collection started"
        ),
    }


def _window(
    window: str,
    periods: dict[int, list[dict]],
    *,
    canonical_pool: str | None,
    pools_total: int,
    bucket_seconds: int,
    max_pools: int,
) -> dict:
    newest_bucket = max(periods)
    current_rows = periods[newest_bucket]
    current = _window_totals(current_rows)
    volume = current["volume_usd"]

    pools: list[dict] = []
    for row in current_rows:
        row_volume = row.get("volume_usd")
        row_buys = row.get("buys")
        row_sells = row.get("sells")
        pools.append(
            {
                "address": row["pool_address"],
                "dex": row.get("dex"),
                "relation": row.get("relation"),
                "is_canonical": row["pool_address"] == canonical_pool,
                "volume_usd": row_volume,
                "volume_share": _share(row_volume, volume),
                "buys": row_buys,
                "sells": row_sells,
                "buy_share": _buy_share(
                    int(row_buys) if row_buys is not None else None,
                    int(row_sells) if row_sells is not None else None,
                ),
            }
        )
    pools.sort(
        key=lambda item: (
            -(item["volume_share"] if item["volume_share"] is not None else -1.0),
            -(item["volume_usd"] if item["volume_usd"] is not None else -1.0),
            item["address"],
        )
    )
    largest = next((p for p in pools if p["volume_share"] is not None), None)

    canonical = None
    if canonical_pool is not None:
        canonical_row = next(
            (p for p in pools if p["address"] == canonical_pool), None
        )
        canonical = {
            "address": canonical_pool,
            "dex": canonical_row["dex"] if canonical_row else None,
            "volume_usd": canonical_row["volume_usd"] if canonical_row else None,
            "buys": canonical_row["buys"] if canonical_row else None,
            "sells": canonical_row["sells"] if canonical_row else None,
            "buy_share": canonical_row["buy_share"] if canonical_row else None,
            "share_of_total": canonical_row["volume_share"] if canonical_row else None,
        }

    history: list[dict] = []
    previous: dict | None = None
    # Oldest first, so each period is compared with the one before it; the list is reversed at
    # the end for display (newest first).
    for bucket in sorted(periods):
        totals = _window_totals(periods[bucket])
        observed_ts = max(int(row["observed_ts"]) for row in periods[bucket])
        change_usd: float | None = None
        change_ratio: float | None = None
        if previous is not None and totals["volume_usd"] is not None:
            if previous["volume_usd"] is not None:
                change_usd = totals["volume_usd"] - previous["volume_usd"]
                if previous["volume_usd"] > 0:
                    change_ratio = totals["volume_usd"] / previous["volume_usd"] - 1.0
        history.append(
            {
                "period_start": _iso(bucket),
                "observed_ts": observed_ts,
                "observed_at": _iso(observed_ts),
                "volume_usd": totals["volume_usd"],
                "buys": totals["buys"],
                "sells": totals["sells"],
                "pools_observed": len(periods[bucket]),
                "volume_change_usd": change_usd,
                "volume_change_ratio": change_ratio,
            }
        )
        previous = totals
    history.reverse()

    observed_pools = len(current_rows)
    complete = observed_pools == pools_total
    partial = bool(current["pools_missing_volume"] or current["missing_counters"])
    if not pools_total:
        coverage = "no pool is known for this mint"
    elif complete:
        coverage = "all known pools contributed to this period"
    else:
        coverage = (
            f"{observed_pools} of {pools_total} known pools contributed to this period; "
            "the total is not token-wide"
        )
    if partial:
        coverage += "; at least one observed pool reported no value for this field"

    return {
        "window": window,
        "observed_ts": max(int(row["observed_ts"]) for row in current_rows),
        "observed_at": _iso(max(int(row["observed_ts"]) for row in current_rows)),
        "period_start": _iso(newest_bucket),
        "period_seconds": int(bucket_seconds),
        "volume_usd": volume,
        "buys": current["buys"],
        "sells": current["sells"],
        "buy_share": current["buy_share"],
        "pools_observed": observed_pools,
        "pools_total": pools_total,
        "complete": complete,
        "partial": partial,
        "pools_missing_volume": current["pools_missing_volume"],
        "largest_pool_address": largest["address"] if largest else None,
        "largest_pool_share": largest["volume_share"] if largest else None,
        "canonical": canonical,
        "pools": pools[: max(0, int(max_pools))],
        "pools_truncated": len(pools) > max_pools,
        "history": history,
        "coverage_note": coverage,
    }


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    from datetime import datetime, timezone

    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
