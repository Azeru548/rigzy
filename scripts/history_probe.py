#!/usr/bin/env python3
"""
Rigzy -- Phase 0 targeted history probe.

The aggregate spike answers "what does a launch cohort look like". This probe
answers the sharper questions that decide feasibility, on a handful of named
pools, and records the exact API behaviour:

  1. Does OHLCV coverage reach pool creation, and does `include_empty_intervals`
     turn skipped no-trade intervals into explicit zero-volume candles?
  2. How many `before_timestamp` pages does hourly history need, and is there an
     API-side floor before creation?
  3. Do `trades/range` and `liquidity_events` work, and what do they return for
     pools of different ages / DEXes?
  4. Is `pool_created_at` consistent between the pool list and pool detail?

Usage:
  COINGECKO_API_KEY=... python scripts/history_probe.py --out data/feasibility/analyst
  COINGECKO_API_KEY=... python scripts/history_probe.py --pools <addr> <addr> ...

Writes probe_<address>.json plus probe_summary.json. Never prints the key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from coingecko_spike import ApiClient, Onchain, candles_from, iso_z, parse_iso, NETWORK

DEFAULT_POOLS = [
    # (label, pool address) -- chosen to span ages and DEXes
    ("pumpswap_438d", "3qCiZdvg6GeU9jr3f57het9FDVuKej4zv5ZeJhmDmpXL"),
    ("orca_124d", "AfrddTGYwCVEQB1gxCAhR8i48o6qtxYqksdVkeLudEhg"),
    ("pumpswap_6d", "DNbigxWkHfPoV3e2VXgdAFD1vNHu1tkhNB7qBxYAUFgc"),
    ("pumpswap_1d", "GuQsbRtgjucbFG21wyvHMAC9zTPSdPJsHS96XoLHt2Rt"),
]


def candle_report(candles: list[list[float]]) -> dict:
    if not candles:
        return {"count": 0, "earliest": None, "latest": None}
    return {
        "count": len(candles),
        "earliest": iso_z(datetime.fromtimestamp(candles[0][0], timezone.utc)),
        "latest": iso_z(datetime.fromtimestamp(candles[-1][0], timezone.utc)),
        "zero_volume_candles": sum(1 for c in candles if c[5] == 0),
        "span_hours": round((candles[-1][0] - candles[0][0]) / 3600, 2),
    }


def probe_pool(api: Onchain, out_dir: Path, label: str, address: str,
               hourly_cap: int, daily_cap: int = 3) -> dict:
    print(f"\n=== {label} {address} ===")
    detail_body = api.pool(address)
    detail = ((detail_body or {}).get("data") or {}).get("attributes", {}) or {}
    created = parse_iso(detail.get("pool_created_at"))
    created_epoch = int(created.timestamp()) if created else None
    result: dict = {
        "label": label,
        "address": address,
        "pool_name": detail.get("name"),
        "pool_created_at": detail.get("pool_created_at"),
        "reserve_in_usd": detail.get("reserve_in_usd"),
    }
    print(f"  created_at={detail.get('pool_created_at')} name={detail.get('name')}")

    # 1. daily depth: skip-empty vs filled
    for mode in ("skip_empty", "fill_empty"):
        candles: list[list[float]] = []
        pages = 0
        before = None
        stop = None
        while pages < daily_cap:
            body = api.ohlcv(address, "day", limit=1000, before_timestamp=before,
                             include_empty=(mode == "fill_empty"))
            pages += 1
            if body is None:
                stop = "request_failed"
                break
            page = candles_from(body)
            if not page:
                stop = "empty_response"
                break
            candles = page + candles
            if created_epoch is None:
                stop = "no_created_at"
                break
            if page[0][0] <= created_epoch + 86400:
                stop = "creation_reached"
                break
            if len(page) < 1000:
                stop = "short_page"
                break
            before = page[0][0] - 1
        else:
            stop = "page_cap"
        rep = candle_report(sorted(candles, key=lambda c: c[0]))
        rep["pages"] = pages
        rep["stop_reason"] = stop
        if created_epoch and rep.get("earliest"):
            rep["gap_after_creation_days"] = round(
                (candles[0][0] - created_epoch) / 86400, 3)
        result[f"daily_{mode}"] = rep
        print(f"  day/{mode:10s} n={rep['count']:5d} earliest={rep['earliest']} "
              f"stop={stop} gap={rep.get('gap_after_creation_days')}d")

    # 2. hourly depth with paging
    hourly: list[list[float]] = []
    pages = 0
    before = None
    stop = None
    while pages < hourly_cap:
        body = api.ohlcv(address, "hour", limit=1000, before_timestamp=before)
        pages += 1
        if body is None:
            stop = "request_failed"
            break
        page = candles_from(body)
        if not page:
            stop = "empty_response"
            break
        hourly = page + hourly
        if created_epoch and page[0][0] <= created_epoch + 3600:
            stop = "creation_reached"
            break
        if len(page) < 1000:
            stop = "short_page"
            break
        before = page[0][0] - 1
    else:
        stop = "page_cap"
    rep = candle_report(sorted(hourly, key=lambda c: c[0]))
    rep["pages"] = pages
    rep["stop_reason"] = stop
    if created_epoch and rep.get("earliest"):
        rep["gap_after_creation_hours"] = round((hourly[0][0] - created_epoch) / 3600, 3)
    result["hourly"] = rep
    print(f"  hour           n={rep['count']:5d} earliest={rep['earliest']} "
          f"pages={pages} stop={stop} gap={rep.get('gap_after_creation_hours')}h")

    # 3. trades/range over the launch window (UNIX seconds, <=30d)
    if created_epoch:
        frm = str(created_epoch)
        to_epoch = int(min(datetime.now(timezone.utc), created + timedelta(days=30)).timestamp())
        trades: list[dict] = []
        pages = 0
        cursor = None
        status_note = None
        while pages < 5:
            body = api.trades_range(address, frm, str(to_epoch), per_page=300, cursor=cursor)
            pages += 1
            if body is None:
                status_note = "request_failed"
                break
            trades.extend([t.get("attributes", {}) for t in body.get("data", []) or []])
            cursor = (body.get("meta") or {}).get("next_cursor")
            if not cursor:
                break
        stamps = sorted(parse_iso(t.get("block_timestamp")) for t in trades
                        if parse_iso(t.get("block_timestamp")))
        result["trades_range"] = {
            "pages": pages,
            "count": len(trades),
            "complete": cursor is None,
            "error": status_note,
            "window_from": iso_z(created),
            "window_to": iso_z(datetime.fromtimestamp(to_epoch, timezone.utc)),
            "earliest_trade": iso_z(stamps[0]) if stamps else None,
            "latest_trade": iso_z(stamps[-1]) if stamps else None,
            "buys": sum(1 for t in trades if t.get("kind") == "buy"),
            "sells": sum(1 for t in trades if t.get("kind") == "sell"),
            "volume_usd": round(sum(float(t.get("volume_in_usd") or 0) for t in trades), 2),
        }
        tr = result["trades_range"]
        print(f"  trades/range   n={tr['count']:5d} pages={pages} complete={tr['complete']} "
              f"buys={tr['buys']} sells={tr['sells']} vol=${tr['volume_usd']} err={tr['error']}")

    # 4. liquidity events
    events: list[dict] = []
    pages = 0
    cursor = None
    note = None
    while pages < 3:
        body = api.liquidity_events(address, per_page=50, cursor=cursor)
        pages += 1
        if body is None:
            note = "request_failed_or_unsupported"
            break
        events.extend([e.get("attributes", {}) for e in body.get("data", []) or []])
        cursor = (body.get("meta") or {}).get("next_cursor")
        if not cursor:
            break
    result["liquidity_events"] = {
        "pages": pages,
        "count": len(events),
        "complete": cursor is None,
        "note": note,
        "earliest": events[-1].get("block_timestamp") if events else None,
        "latest": events[0].get("block_timestamp") if events else None,
        "adds": sum(1 for e in events if e.get("kind") == "add"),
        "removes": sum(1 for e in events if e.get("kind") == "remove"),
    }
    le = result["liquidity_events"]
    print(f"  liq_events     n={le['count']:5d} adds={le['adds']} removes={le['removes']} "
          f"note={le['note']}")

    (out_dir / f"probe_{address}.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rigzy Phase 0 history probe")
    ap.add_argument("--out", default="data/feasibility/analyst")
    ap.add_argument("--pools", nargs="*", default=None,
                    help="pool addresses (labels become their index)")
    ap.add_argument("--hourly-page-cap", type=int, default=25)
    ap.add_argument("--min-interval", type=float, default=0.35)
    ap.add_argument("--tier", choices=["pro", "demo"], default="pro")
    args = ap.parse_args(argv)

    if not os.environ.get("COINGECKO_API_KEY", "").strip():
        print("FATAL: COINGECKO_API_KEY is not set.", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    api = ApiClient(backend="coingecko", tier=args.tier,
                    min_interval=args.min_interval, max_requests=0, out_dir=out_dir)
    onchain = Onchain(api)

    targets = ([(f"pool_{i}", a) for i, a in enumerate(args.pools)]
               if args.pools else DEFAULT_POOLS)

    print(f"network={NETWORK} pools={len(targets)} hourly_page_cap={args.hourly_page_cap}")
    results = [probe_pool(onchain, out_dir, label, addr, args.hourly_page_cap)
               for label, addr in targets]

    summary = {
        "generated_at": iso_z(datetime.now(timezone.utc)),
        "network": NETWORK,
        "requests_made": api.requests_made,
        "status_counts": {str(s): sum(1 for e in api.ledger if e.get("status") == s)
                          for s in {e.get("status") for e in api.ledger}},
        "errors": [{"label": e.get("label"), "status": e.get("status"),
                    "body": (e.get("body") or "")[:240]} for e in api.errors],
        "pools": results,
    }
    (out_dir / "probe_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nrequests={api.requests_made} errors={len(api.errors)} -> {out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
