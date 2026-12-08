#!/usr/bin/env python3
"""
Rigzy -- Phase 1 probes for endpoints Phase 0 left as [UNKNOWN].

Time-boxed investigation. Every probe records the raw outcome; an endpoint is only
recommended for the architecture if a real response shows it is useful.

Probes
  A. minute / second OHLCV   : does it reach a pool's launch, and how deep is it?
  B. token-wide OHLCV        : per-token series across pools (aggregation without dedupe)
  C. token-wide trades       : /tokens/{mint}/trades and /trades/range
  D. pools megafilter        : can we enumerate pools by creation date (age control)?
  E. include_empty_intervals : filled vs default over a launch window

Usage:
  set -a; . ./.env; set +a
  python scripts/phase1_probes.py --out data/phase1/probes

Writes one JSON per probe plus probe_index.json. Never prints the API key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from coingecko_spike import ApiClient, iso_z, parse_iso, candles_from, NETWORK

# A pump.fun-migrated pool with a known 6-day life, and a 0.5-day-old pool.
FRESH_POOL = "DNbigxWkHfPoV3e2VXgdAFD1vNHu1tkhNB7qBxYAUFgc"      # FUNNY / SOL, pumpswap
FRESH_MINT = "GVzhPxhxLNBvV7jQJBBa5RvzGexxm6PxcE2NGohLpump"
OLDER_POOL = "3qCiZdvg6GeU9jr3f57het9FDVuKej4zv5ZeJhmDmpXL"      # Pois / SOL, 438d
OLDER_MINT = "CM65K38bqGePYkNQBjGRRDYMhyxgh9xTQg2HPQTFpump"


def fetch(api: ApiClient, path: str, params: dict, label: str) -> tuple[int | None, dict]:
    body = api.get(path, params, label=label, allow_error=True)
    status = next((e["status"] for e in reversed(api.ledger) if e["label"] == label), None)
    return status, (body or {})


def summarise(body: dict) -> dict:
    data = body.get("data")
    if isinstance(data, list):
        return {"data_is": "list", "n": len(data),
                "first_keys": sorted((data[0] or {}).get("attributes", {}).keys())[:14] if data else []}
    if isinstance(data, dict):
        attrs = data.get("attributes") or {}
        return {"data_is": "object", "type": data.get("type"),
                "attr_keys": sorted(attrs.keys())[:14],
                "n": len(attrs.get("ohlcv_list") or []) if "ohlcv_list" in attrs else None}
    return {"data_is": type(data).__name__}


def probe_minute(api: ApiClient, out: Path) -> dict:
    res: dict = {"probe": "minute_second_ohlcv", "pool": FRESH_POOL}
    created = None
    for tf, agg in (("minute", 1), ("minute", 5), ("second", 1)):
        label = f"probe_min_{tf}{agg}"
        status, body = fetch(api, f"/networks/{NETWORK}/pools/{FRESH_POOL}/ohlcv/{tf}",
                             {"aggregate": agg, "limit": 1000, "currency": "usd", "token": "base"},
                             label)
        candles = candles_from(body)
        key = f"{tf}_agg{agg}"
        if not candles:
            res[key] = {"status": status, "count": 0, **summarise(body)}
            continue
        oldest = datetime.fromtimestamp(candles[0][0], tz=timezone.utc)
        res[key] = {
            "status": status, "count": len(candles),
            "earliest": iso_z(oldest), "latest": iso_z(datetime.fromtimestamp(candles[-1][0], tz=timezone.utc)),
            "span_hours": round((candles[-1][0] - candles[0][0]) / 3600, 2),
        }
        # how far back does the deepest page reach?
        oldest_epoch = candles[0][0]
        status2, body2 = fetch(api, f"/networks/{NETWORK}/pools/{FRESH_POOL}/ohlcv/{tf}",
                               {"aggregate": agg, "limit": 1000, "currency": "usd",
                                "token": "base", "before_timestamp": oldest_epoch - 1},
                               f"probe_min_{tf}{agg}_page2")
        older = candles_from(body2)
        res[key]["page2_count"] = len(older)
        res[key]["page2_earliest"] = iso_z(datetime.fromtimestamp(older[0][0], tz=timezone.utc)) if older else None
        res[key]["page_reaches_creation"] = bool(older)
    # compare against pool creation
    status, body = fetch(api, f"/networks/{NETWORK}/pools/{FRESH_POOL}", {"include": "dex"}, "probe_min_detail")
    attrs = (body.get("data") or {}).get("attributes") or {}
    res["pool_created_at"] = attrs.get("pool_created_at")
    res["verdict"] = "see per-timeframe page_reaches_creation"
    (out / "probe_minute.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def probe_token_wide(api: ApiClient, out: Path) -> dict:
    res: dict = {"probe": "token_wide_ohlcv_trades", "mint": OLDER_MINT, "pool": OLDER_POOL}
    created = parse_iso("2025-09-25T05:26:21Z")
    before = int((created + timedelta(days=8)).timestamp())

    status, body = fetch(api, f"/networks/{NETWORK}/tokens/{OLDER_MINT}/ohlcv/hour",
                         {"aggregate": 1, "limit": 1000, "currency": "usd",
                          "before_timestamp": before}, "probe_tok_hour")
    c = candles_from(body)
    res["tokens_ohlcv_hour"] = {"status": status, "count": len(c),
                                "earliest": iso_z(datetime.fromtimestamp(c[0][0], tz=timezone.utc)) if c else None,
                                "latest": iso_z(datetime.fromtimestamp(c[-1][0], tz=timezone.utc)) if c else None}

    status, body = fetch(api, f"/networks/{NETWORK}/tokens/{OLDER_MINT}/ohlcv/day",
                         {"limit": 1000, "currency": "usd", "before_timestamp": int((created + timedelta(days=10)).timestamp())},
                         "probe_tok_day")
    c = candles_from(body)
    res["tokens_ohlcv_day"] = {"status": status, "count": len(c),
                               "earliest": iso_z(datetime.fromtimestamp(c[0][0], tz=timezone.utc)) if c else None,
                               "latest": iso_z(datetime.fromtimestamp(c[-1][0], tz=timezone.utc)) if c else None}

    status, body = fetch(api, f"/networks/{NETWORK}/tokens/{OLDER_MINT}/trades",
                         {"per_page": 300, "trading_period": "1d"}, "probe_tok_trades")
    rows = (body.get("data") or []) if isinstance(body.get("data"), list) else []
    res["tokens_trades"] = {"status": status, "count": len(rows),
                            "has_cursor": bool(((body.get("meta") or {}).get("next_cursor"))),
                            "has_pool_id": bool(rows and "pool" in json.dumps(rows[0])[:4000])}
    if rows:
        res["tokens_trades"]["sample_keys"] = sorted(rows[0].get("attributes", {}).keys())

    from_e = int(created.timestamp())
    to_e = int((created + timedelta(days=3)).timestamp())
    status, body = fetch(api, f"/networks/{NETWORK}/tokens/{OLDER_MINT}/trades/range",
                         {"from": str(from_e), "to": str(to_e), "per_page": 300}, "probe_tok_range")
    rows = (body.get("data") or []) if isinstance(body.get("data"), list) else []
    res["tokens_trades_range"] = {
        "status": status, "count": len(rows),
        "has_cursor": bool(((body.get("meta") or {}).get("next_cursor"))),
        "earliest": min((r.get("attributes", {}).get("block_timestamp") for r in rows), default=None),
        "latest": max((r.get("attributes", {}).get("block_timestamp") for r in rows), default=None),
    }
    (out / "probe_token_wide.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def probe_megafilter(api: ApiClient, out: Path) -> dict:
    res: dict = {"probe": "pools_megafilter"}
    status, body = fetch(api, "/pools/megafilter",
                         {"networks": NETWORK, "sort": "pool_created_at_desc", "page": 1,
                          "include": "base_token,quote_token,dex"}, "probe_megafilter_p1")
    rows = body.get("data") or [] if isinstance(body.get("data"), list) else []
    res["page1"] = {
        "status": status, "count": len(rows),
        "attr_keys": sorted((rows[0].get("attributes", {}) or {}).keys())[:20] if rows else [],
        "created_dates": sorted({(r.get("attributes", {}) or {}).get("pool_created_at", "")[:10] for r in rows})[:6],
    }
    if rows:
        created = [(r.get("attributes", {}) or {}).get("pool_created_at") for r in rows]
        res["page1"]["newest"] = max(created)
        res["page1"]["oldest_on_page"] = min(created)

    status, body = fetch(api, "/pools/megafilter",
                         {"networks": NETWORK, "sort": "pool_created_at_desc", "page": 3,
                          "include": "base_token,quote_token,dex"}, "probe_megafilter_p3")
    rows3 = body.get("data") or [] if isinstance(body.get("data"), list) else []
    res["page3"] = {"status": status, "count": len(rows3)}
    if rows3:
        created = [(r.get("attributes", {}) or {}).get("pool_created_at") for r in rows3]
        res["page3"]["oldest_on_page"] = min(created)
        res["page3"]["newest"] = max(created)

    # Can it filter old pools by age proxies (used for cohort backfill)?
    status, body = fetch(api, "/pools/megafilter",
                         {"networks": NETWORK, "sort": "h24_volume_usd_desc",
                          "reserve_in_usd_min": 50000, "page": 1}, "probe_megafilter_filtered")
    rows_f = body.get("data") or [] if isinstance(body.get("data"), list) else []
    res["filtered"] = {"status": status, "count": len(rows_f),
                       "created_dates": sorted({(r.get("attributes", {}) or {}).get("pool_created_at", "")[:10]
                                                for r in rows_f})[:4]}
    res["verdict"] = "usable" if res["page1"]["status"] == 200 and res["page1"]["count"] else "unusable"
    (out / "probe_megafilter.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def probe_empty_intervals(api: ApiClient, out: Path) -> dict:
    created = parse_iso("2026-12-01T14:40:19Z")  # FUNNY / SOL
    before = int((created + timedelta(hours=26)).timestamp())
    res: dict = {"probe": "include_empty_intervals_launch_window",
                 "pool": FRESH_POOL, "window": f"creation .. creation+26h"}
    for mode in (False, True):
        label = f"probe_empty_{'filled' if mode else 'default'}"
        status, body = fetch(api, f"/networks/{NETWORK}/pools/{FRESH_POOL}/ohlcv/hour",
                             {"aggregate": 1, "limit": 1000, "currency": "usd", "token": "base",
                              "before_timestamp": before, "include_empty_intervals": "true" if mode else None},
                             label)
        c = candles_from(body)
        res["filled" if mode else "default"] = {
            "status": status, "count": len(c),
            "earliest": iso_z(datetime.fromtimestamp(c[0][0], tz=timezone.utc)) if c else None,
            "latest": iso_z(datetime.fromtimestamp(c[-1][0], tz=timezone.utc)) if c else None,
            "zero_volume": sum(1 for x in c if x[5] == 0),
            "expected_hours_26": 26,
        }
    (out / "probe_empty_intervals.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rigzy Phase 1 endpoint probes")
    ap.add_argument("--out", default="data/phase1/probes")
    ap.add_argument("--min-interval", type=float, default=0.3)
    args = ap.parse_args(argv)

    if not os.environ.get("COINGECKO_API_KEY", "").strip():
        print("FATAL: COINGECKO_API_KEY is not set.", file=sys.stderr)
        return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    api = ApiClient(backend="coingecko", tier="pro", min_interval=args.min_interval,
                    max_requests=0, out_dir=out)

    results = {}
    for name, fn in (("minute", probe_minute), ("token_wide", probe_token_wide),
                     ("megafilter", probe_megafilter), ("empty_intervals", probe_empty_intervals)):
        print(f"\n=== probe: {name} ===")
        try:
            results[name] = fn(api, out)
            print(json.dumps(results[name], indent=2)[:1400])
        except Exception as exc:  # a probe must never kill the run
            results[name] = {"probe": name, "error": f"{type(exc).__name__}: {exc}"}
            print("  FAILED:", results[name]["error"])

    index = {
        "generated_at": iso_z(datetime.now(timezone.utc)),
        "requests_made": api.requests_made,
        "status_counts": {str(s): sum(1 for e in api.ledger if e.get("status") == s)
                          for s in {e.get("status") for e in api.ledger}},
        "probes": results,
        "errors": [{"label": e.get("label"), "status": e.get("status"),
                    "body": (e.get("body") or "")[:200]} for e in api.errors],
    }
    (out / "probe_index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"\nrequests={api.requests_made} errors={len(api.errors)} -> {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
