"""P2 — forward trading-flow and reserve observations.

The list feeds Rigzy already pays for return a ``transactions`` block (buys, sells, buyers,
sellers, unique traders for m5…h24), a ``volume_usd`` block with the same windows, plus
``fdv_usd``, ``market_cap_usd`` and ``base_token_price_usd``. Nothing in the pipeline stored
them. This module records them, at no extra request and no extra credit, from the response body
that produced the pool row.

Three rules shape the implementation:

* **A rolling window is not a trade.** ``h24.buys`` is what the source counted over the 24 hours
  before the body was produced. It is stored with the instant of the body (``observed_ts``), never
  attributed to launch, and never differenced into a per-hour trade count.
* **The same body is the same observation.** ``observed_ts`` is the response's fetch time, and
  ``(pool_address, observed_ts, window)`` is the natural key, so a cache hit, a retry or a rerun
  over the same cached page cannot append a duplicate row.
* **Collection never breaks ingestion.** Writes run after the page/plan transaction, in their own
  guarded transaction. A failure is counted and logged; the pool, token and candle rows of the run
  are already committed and stay valid.

Only rows whose pool already exists are written (the FK is real). A pool that discovery rejected,
or that resolution has not written yet, is skipped and counted.

Retention is explicit and configurable (`FLOW_RETENTION_DAYS`, `RESERVE_RETENTION_DAYS`); the
``--prune`` command applies it. Nothing is deleted automatically by a job.

CLI::

    python -m backend.jobs.flow --prune
    python -m backend.jobs.flow --prune --flow-retention-days 14 --reserve-retention-days 90
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from backend.config import (
    db_path,
    flow_retention_days,
    reserve_retention_days,
)
from backend.db.migrate import init_db
from backend.jobs.runlog import tx as _tx

LOGGER = logging.getLogger("rigzy.flow")

DAY = 86400

#: Rolling windows the feed returns, in the order they grow.
FLOW_WINDOWS: tuple[str, ...] = ("m5", "m15", "m30", "h1", "h6", "h24")

#: Only these keys of the response's ``transactions`` block are counters.
_COUNT_FIELDS = ("buys", "sells", "buyers", "sellers", "unique_traders")


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def _pool_address(attributes: dict, item: dict) -> str | None:
    """Prefer ``attributes.address``; fall back to a resource id's ``solana_`` suffix."""
    address = attributes.get("address")
    if isinstance(address, str) and address.strip():
        return address.strip()
    resource_id = item.get("id")
    if isinstance(resource_id, str):
        _, sep, suffix = resource_id.partition("_")
        if sep and suffix:
            return suffix
    return None


def _float_or_none(value: object) -> float | None:
    """A finite, non-negative number, or ``NULL``. A malformed field is never a zero."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _count_or_none(value: object) -> int | None:
    number = _float_or_none(value)
    if number is None or number != int(number):
        return None
    return int(number)


def _block(attributes: dict, key: str) -> dict:
    value = attributes.get(key)
    return value if isinstance(value, dict) else {}


def parse_flow(item: object, *, observed_ts: int, source: str) -> list[dict]:
    """One feed item → the rolling-window rows it contains. No row when it holds no values.

    The result is plain dicts (not dataclasses) because the fields are written straight to one
    table; a missing or malformed field stays ``None`` and is never coerced to zero.
    """
    if not isinstance(item, dict):
        return []
    attributes = item.get("attributes")
    if not isinstance(attributes, dict):
        return []
    address = _pool_address(attributes, item)
    if address is None:
        return []

    transactions = _block(attributes, "transactions")
    volumes = _block(attributes, "volume_usd")
    fdv = _float_or_none(attributes.get("fdv_usd"))
    market_cap = _float_or_none(attributes.get("market_cap_usd"))
    price = _float_or_none(attributes.get("base_token_price_usd"))

    rows: list[dict] = []
    for window in FLOW_WINDOWS:
        counters = transactions.get(window)
        counters = counters if isinstance(counters, dict) else {}
        volume = _float_or_none(volumes.get(window))
        row = {
            "pool_address": address,
            "observed_ts": int(observed_ts),
            "window": window,
            "buys": _count_or_none(counters.get("buys")),
            "sells": _count_or_none(counters.get("sells")),
            "buyers": _count_or_none(counters.get("buyers")),
            "sellers": _count_or_none(counters.get("sellers")),
            "unique_traders": _count_or_none(counters.get("unique_traders")),
            "volume_usd": volume,
            "fdv_usd": fdv,
            "market_cap_usd": market_cap,
            "base_price_usd": price,
            "source": source,
        }
        if all(row[name] is None for name in (*_COUNT_FIELDS, "volume_usd")):
            # Nothing measured in this window: an empty row would be a fabricated observation.
            continue
        rows.append(row)
    return rows


def parse_reserve(item: object, *, observed_ts: int, source: str) -> dict | None:
    """One feed item → its ``reserve_in_usd`` observation, or ``None`` when it has no value."""
    if not isinstance(item, dict):
        return None
    attributes = item.get("attributes")
    if not isinstance(attributes, dict):
        return None
    address = _pool_address(attributes, item)
    reserve = _float_or_none(attributes.get("reserve_in_usd"))
    if address is None or reserve is None:
        return None
    return {
        "pool_address": address,
        "observed_ts": int(observed_ts),
        "reserve_usd": reserve,
        "source": source,
    }


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
_FLOW_UPSERT = """
INSERT INTO pool_flow_snapshot (
  pool_address, observed_ts, window, buys, sells, buyers, sellers, unique_traders,
  volume_usd, fdv_usd, market_cap_usd, base_price_usd, source, retrieved_at
) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(pool_address, observed_ts, window) DO NOTHING
"""

_RESERVE_UPSERT = """
INSERT INTO pool_reserve (pool_address, observed_ts, reserve_usd, source, retrieved_at)
VALUES (?,?,?,?,?)
ON CONFLICT(pool_address, observed_ts) DO NOTHING
"""


def record_observations(
    conn: sqlite3.Connection,
    items: list,
    *,
    source: str,
    observed_ts: int,
    retrieved_at: int,
    counters: dict | None = None,
) -> dict:
    """Write the flow and reserve rows carried by one already-fetched response.

    ``observed_ts`` is the body's fetch time and is the dedupe key: reprocessing the same cached
    response inserts nothing. The write is a separate transaction, and any database error is
    reported instead of raised, so a collection failure cannot roll back the ingestion that
    produced the pool rows.

    Returns counters ``{flow_inserted, reserve_inserted, skipped_no_pool, failed}``.
    """
    counts = {"flow_inserted": 0, "reserve_inserted": 0, "skipped_no_pool": 0, "failed": False}
    if not items:
        return counts

    flow_rows: list[dict] = []
    reserve_rows: list[dict] = []
    for item in items:
        flow_rows.extend(parse_flow(item, observed_ts=observed_ts, source=source))
        reserve = parse_reserve(item, observed_ts=observed_ts, source=source)
        if reserve is not None:
            reserve_rows.append(reserve)
    if not flow_rows and not reserve_rows:
        return counts

    addresses = sorted({row["pool_address"] for row in (*flow_rows, *reserve_rows)})
    known: set[str] = set()
    for start in range(0, len(addresses), 400):
        chunk = addresses[start : start + 400]
        placeholders = ",".join("?" * len(chunk))
        known.update(
            row[0]
            for row in conn.execute(
                f"SELECT address FROM pool WHERE address IN ({placeholders})", chunk
            )
        )

    counts["skipped_no_pool"] = sum(1 for address in addresses if address not in known)
    flow_rows = [row for row in flow_rows if row["pool_address"] in known]
    reserve_rows = [row for row in reserve_rows if row["pool_address"] in known]

    try:
        with _tx(conn):
            for row in flow_rows:
                cursor = conn.execute(
                    _FLOW_UPSERT,
                    (
                        row["pool_address"],
                        row["observed_ts"],
                        row["window"],
                        row["buys"],
                        row["sells"],
                        row["buyers"],
                        row["sellers"],
                        row["unique_traders"],
                        row["volume_usd"],
                        row["fdv_usd"],
                        row["market_cap_usd"],
                        row["base_price_usd"],
                        row["source"],
                        int(retrieved_at),
                    ),
                )
                counts["flow_inserted"] += max(0, cursor.rowcount)
            for row in reserve_rows:
                cursor = conn.execute(
                    _RESERVE_UPSERT,
                    (
                        row["pool_address"],
                        row["observed_ts"],
                        row["reserve_usd"],
                        row["source"],
                        int(retrieved_at),
                    ),
                )
                counts["reserve_inserted"] += max(0, cursor.rowcount)
    except sqlite3.Error as exc:
        counts["failed"] = True
        counts["flow_inserted"] = 0
        counts["reserve_inserted"] = 0
        _log(
            "flow_write_failed",
            source=source,
            observed_ts=observed_ts,
            error=f"{type(exc).__name__}: {exc}",
        )

    if counters is not None:
        counters["flow_inserted"] = counters.get("flow_inserted", 0) + counts["flow_inserted"]
        counters["reserve_inserted"] = (
            counters.get("reserve_inserted", 0) + counts["reserve_inserted"]
        )
        counters["flow_skipped_no_pool"] = (
            counters.get("flow_skipped_no_pool", 0) + counts["skipped_no_pool"]
        )
        if counts["failed"]:
            counters["flow_failed"] = counters.get("flow_failed", 0) + 1
    return counts


# --------------------------------------------------------------------------- #
# retention
# --------------------------------------------------------------------------- #
def prune_observations(
    conn: sqlite3.Connection,
    *,
    now: int,
    flow_days: int | None = None,
    reserve_days: int | None = None,
) -> dict:
    """Delete observations older than the configured retention. Returns removed row counts.

    Retention is applied to ``observed_ts`` (the source clock), not to ``retrieved_at``, so a
    late-arriving cached body cannot keep a stale observation alive.
    """
    flow_days = flow_retention_days() if flow_days is None else int(flow_days)
    reserve_days = reserve_retention_days() if reserve_days is None else int(reserve_days)
    if flow_days < 1 or reserve_days < 1:
        raise ValueError("retention must be at least one day")

    flow_cutoff = int(now) - flow_days * DAY
    reserve_cutoff = int(now) - reserve_days * DAY
    with _tx(conn):
        flow_removed = conn.execute(
            "DELETE FROM pool_flow_snapshot WHERE observed_ts < ?", (flow_cutoff,)
        ).rowcount
        reserve_removed = conn.execute(
            "DELETE FROM pool_reserve WHERE observed_ts < ?", (reserve_cutoff,)
        ).rowcount
    removed = {"flow": max(0, flow_removed), "reserve": max(0, reserve_removed)}
    _log("pruned", now=now, flow_days=flow_days, reserve_days=reserve_days, **removed)
    return removed


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.flow",
        description="Rigzy P2 — prune forward trading-flow and reserve observations.",
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument("--prune", action="store_true", help="delete observations past retention")
    parser.add_argument(
        "--flow-retention-days",
        type=int,
        default=None,
        help=f"flow rows to keep (default: FLOW_RETENTION_DAYS or {flow_retention_days()})",
    )
    parser.add_argument(
        "--reserve-retention-days",
        type=int,
        default=None,
        help=f"reserve rows to keep (default: RESERVE_RETENTION_DAYS or {reserve_retention_days()})",
    )
    parser.add_argument("--dry-run", action="store_true", help="count what would be removed")
    parser.add_argument("--report", default=None, help="write a JSON report here")
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    if not args.prune:
        print("flow: nothing to do; pass --prune", file=sys.stderr)
        return 1

    now = int(time.time())
    path = Path(args.db) if args.db else db_path()
    conn = None
    try:
        conn = init_db(path)
        if args.dry_run:
            flow_days = args.flow_retention_days or flow_retention_days()
            reserve_days = args.reserve_retention_days or reserve_retention_days()
            flow_cutoff = now - flow_days * DAY
            reserve_cutoff = now - reserve_days * DAY
            removed = {
                "flow": conn.execute(
                    "SELECT count(*) FROM pool_flow_snapshot WHERE observed_ts < ?",
                    (flow_cutoff,),
                ).fetchone()[0],
                "reserve": conn.execute(
                    "SELECT count(*) FROM pool_reserve WHERE observed_ts < ?",
                    (reserve_cutoff,),
                ).fetchone()[0],
            }
            report = {
                "pruned_at": _iso(now),
                "dry_run": True,
                "flow_retention_days": flow_days,
                "reserve_retention_days": reserve_days,
                "would_remove": removed,
            }
        else:
            removed = prune_observations(
                conn,
                now=now,
                flow_days=args.flow_retention_days,
                reserve_days=args.reserve_retention_days,
            )
            report = {
                "pruned_at": _iso(now),
                "dry_run": False,
                "flow_retention_days": args.flow_retention_days or flow_retention_days(),
                "reserve_retention_days": args.reserve_retention_days or reserve_retention_days(),
                "removed": removed,
            }
    except (sqlite3.Error, ValueError) as exc:
        print(f"flow: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()

    print(json.dumps(report, indent=2, sort_keys=True))
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"report written to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
