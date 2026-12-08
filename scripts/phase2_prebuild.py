#!/usr/bin/env python3
"""
Rigzy -- Phase 2 pre-build checks.

Three things the MVP spec must not assume:
  A. numerical equivalence : token-wide OHLCV vs canonical-pool OHLCV
  B. credit accounting     : does the API expose per-request credit/limit headers?
  C. real limits           : what does the Analyst entitlement actually allow per minute?

Each check writes its own JSON/CSV under --out and never prints the API key.

Usage:
  set -a; . ./.env; set +a
  python scripts/phase2_prebuild.py --check all --out data/phase2/prebuild
  python scripts/phase2_prebuild.py --check limits --burst 200 --workers 12
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import statistics as st
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from coingecko_spike import ApiClient, candles_from, iso_z, parse_iso, now_utc, NETWORK

BASE_ONCHAIN = "https://pro-api.coingecko.com/api/v3/onchain"
BASE_API = "https://pro-api.coingecko.com/api/v3"
KEY_RE = re.compile(r"CG-[A-Za-z0-9]{6,}")


def headers() -> dict:
    return {"x-cg-pro-api-key": os.environ.get("COINGECKO_API_KEY", "").strip(),
            "Accept": "application/json",
            "User-Agent": "rigzy-phase2-prebuild/1.0"}


def mask(value: str) -> str:
    return KEY_RE.sub("CG-***", str(value))


# --------------------------------------------------------------------------- #
# A. token-wide vs canonical-pool OHLCV
# --------------------------------------------------------------------------- #
def rel(a: float, b: float) -> float | None:
    if a is None or b is None:
        return None
    denom = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / denom


def compare_series(pool_c: list[list[float]], token_c: list[list[float]]) -> dict:
    p = {int(c[0]): c for c in pool_c}
    t = {int(c[0]): c for c in token_c}
    overlap = sorted(set(p) & set(t))
    close_diffs = [rel(p[k][4], t[k][4]) for k in overlap]
    close_diffs = [d for d in close_diffs if d is not None]
    vol_p = sum(c[5] for c in pool_c)
    vol_t = sum(c[5] for c in token_c)
    return {
        "pool_candles": len(pool_c),
        "token_candles": len(token_c),
        "overlap_candles": len(overlap),
        "pool_first_ts": iso_z(datetime.fromtimestamp(min(p), tz=timezone.utc)) if p else None,
        "token_first_ts": iso_z(datetime.fromtimestamp(min(t), tz=timezone.utc)) if t else None,
        "first_ts_delta_s": (min(t) - min(p)) if (p and t) else None,
        "close_rel_diff_median": round(st.median(close_diffs), 8) if close_diffs else None,
        "close_rel_diff_max": round(max(close_diffs), 8) if close_diffs else None,
        "close_exact_match_pct": round(100 * sum(1 for d in close_diffs if d < 1e-9) / len(close_diffs), 1)
                                 if close_diffs else None,
        "volume_pool_usd": round(vol_p, 2),
        "volume_token_usd": round(vol_t, 2),
        "volume_ratio": round(vol_t / vol_p, 6) if vol_p else None,
    }


def check_equivalence(out: Path, limit: int, min_interval: float) -> dict:
    rows = list(csv.DictReader((Path("data/phase1") / "token_recall_mature.csv").open(encoding="utf-8")))
    # prefer tokens with several pools: that is where the two series can diverge
    rows.sort(key=lambda r: -int(r["pools_found"]))
    picks = rows[:limit]
    api = ApiClient(backend="coingecko", tier="pro", min_interval=min_interval,
                    max_requests=0, out_dir=out)
    results = []
    for r in picks:
        mint, pool = r["launched_mint"], r["canonical_pool"]
        created = parse_iso(r["canonical_created_at"])
        now = now_utc()
        before = int(min(created + timedelta(days=8), now).timestamp())
        entry = {"symbol": r["symbol"], "mint": mint, "canonical_pool": pool,
                 "pools_for_mint": int(r["pools_found"]), "age_days": r["age_days"]}
        for tf in ("hour", "day"):
            pc = candles_from(api.get(f"/networks/{NETWORK}/pools/{pool}/ohlcv/{tf}",
                                      {"aggregate": 1, "limit": 1000, "currency": "usd",
                                       "token": mint, "before_timestamp": before},
                                      label=f"eq_pool_{tf}:{pool}"))
            tc = candles_from(api.get(f"/networks/{NETWORK}/tokens/{mint}/ohlcv/{tf}",
                                      {"aggregate": 1, "limit": 1000, "currency": "usd",
                                       "before_timestamp": before},
                                      label=f"eq_token_{tf}:{mint}"))
            entry[tf] = compare_series(sorted(pc), sorted(tc))
        h = entry["hour"]
        entry["verdict"] = (
            "EQUIVALENT" if (h["overlap_candles"] and h["close_rel_diff_max"] is not None
                             and h["close_rel_diff_max"] < 1e-6
                             and h["volume_ratio"] is not None and abs(h["volume_ratio"] - 1) < 1e-6)
            else "DIVERGENT" if h["overlap_candles"] else "NO_OVERLAP")
        results.append(entry)
        print(f"  {entry['symbol'][:14]:<14} pools={entry['pools_for_mint']:>3} "
              f"hour: pool={h['pool_candles']:>4} token={h['token_candles']:>4} "
              f"overlap={h['overlap_candles']:>4} maxdiff={h['close_rel_diff_max']} "
              f"volratio={h['volume_ratio']} -> {entry['verdict']}")

    out.mkdir(parents=True, exist_ok=True)
    with (out / "equivalence.csv").open("w", newline="", encoding="utf-8") as fh:
        names = ["symbol", "mint", "canonical_pool", "pools_for_mint", "age_days", "verdict",
                 "hour_pool_candles", "hour_token_candles", "hour_overlap_candles",
                 "hour_first_ts_delta_s", "hour_close_rel_diff_median", "hour_close_rel_diff_max",
                 "hour_close_exact_match_pct", "hour_volume_ratio",
                 "day_pool_candles", "day_token_candles", "day_overlap_candles",
                 "day_close_rel_diff_max", "day_volume_ratio"]
        w = csv.DictWriter(fh, fieldnames=names)
        w.writeheader()
        for e in results:
            w.writerow({
                "symbol": e["symbol"], "mint": e["mint"], "canonical_pool": e["canonical_pool"],
                "pools_for_mint": e["pools_for_mint"], "age_days": e["age_days"], "verdict": e["verdict"],
                **{f"hour_{k}": e["hour"][k] for k in
                   ("pool_candles", "token_candles", "overlap_candles", "first_ts_delta_s",
                    "close_rel_diff_median", "close_rel_diff_max", "close_exact_match_pct", "volume_ratio")},
                **{f"day_{k}": e["day"][k] for k in
                   ("pool_candles", "token_candles", "overlap_candles", "close_rel_diff_max", "volume_ratio")},
            })

    summary = {
        "tokens_tested": len(results),
        "verdicts": {v: sum(1 for e in results if e["verdict"] == v)
                     for v in {e["verdict"] for e in results}},
        "requests_made": api.requests_made,
        "status_counts": {str(s): sum(1 for x in api.ledger if x.get("status") == s)
                          for s in {x.get("status") for x in api.ledger}},
        "rows": results,
    }
    (out / "equivalence_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"  -> {summary['verdicts']} in {api.requests_made} requests")
    return summary


# --------------------------------------------------------------------------- #
# B. credit / limit headers
# --------------------------------------------------------------------------- #
def check_headers(out: Path) -> dict:
    rows = list(csv.DictReader((Path("data/phase1") / "token_recall_mature.csv").open(encoding="utf-8")))
    pool = rows[0]["canonical_pool"]
    mint = rows[0]["launched_mint"]
    probes = [
        ("ping", f"{BASE_API}/ping", {}),
        ("pool_detail", f"{BASE_ONCHAIN}/networks/{NETWORK}/pools/{pool}", {"include": "dex"}),
        ("ohlcv_hour", f"{BASE_ONCHAIN}/networks/{NETWORK}/pools/{pool}/ohlcv/hour",
         {"limit": 100, "currency": "usd", "token": mint}),
        ("token_pools", f"{BASE_ONCHAIN}/networks/{NETWORK}/tokens/{mint}/pools", {"page": 1}),
    ]
    wanted = re.compile(r"(credit|rate|limit|remain|quota|consum|cost|plan|tier|reset)", re.I)
    result = {"header_names_seen": [], "usage_headers": {}, "probes": []}
    all_names: set[str] = set()
    for name, url, params in probes:
        resp = requests.get(url, params=params, headers=headers(), timeout=30)
        names = {k.lower(): v for k, v in resp.headers.items()}
        all_names.update(names)
        hits = {k: mask(v) for k, v in names.items() if wanted.search(k)}
        result["usage_headers"].update(hits)
        result["probes"].append({
            "probe": name, "status": resp.status_code,
            "usage_headers": hits,
            "body_keys": sorted((resp.json() or {}).keys())[:8] if resp.headers.get("content-type", "").startswith("application/json") else [],
        })
        time.sleep(0.3)
    result["header_names_seen"] = sorted(all_names)
    out.mkdir(parents=True, exist_ok=True)
    (out / "limits_headers.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"  usage headers found: {result['usage_headers'] or 'NONE'}")
    print(f"  all header names: {result['header_names_seen']}")
    return result


# --------------------------------------------------------------------------- #
# C. real throughput / 429 ceiling
# --------------------------------------------------------------------------- #
def burst(out: Path, total: int, workers: int, url: str, params: dict) -> dict:
    started = time.monotonic()
    latencies: list[float] = []
    statuses: dict[str, int] = {}
    first_429_at: float | None = None
    retry_after: list[str] = []
    done = 0

    def one(_: int) -> tuple:
        s = time.monotonic()
        try:
            r = requests.get(url, params=params, headers=headers(), timeout=30)
            return r.status_code, (time.monotonic() - s) * 1000, r.headers.get("Retry-After"), \
                   mask(r.headers.get("x-ratelimit-remaining", "") or "")
        except requests.RequestException as exc:
            return f"ERR:{type(exc).__name__}", (time.monotonic() - s) * 1000, None, ""

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(one, i) for i in range(total)]
        for f in as_completed(futures):
            status, ms, ra, remaining = f.result()
            done += 1
            statuses[str(status)] = statuses.get(str(status), 0) + 1
            latencies.append(ms)
            if status == 429:
                if first_429_at is None:
                    first_429_at = done
                if ra:
                    retry_after.append(ra)
    elapsed = time.monotonic() - started
    res = {
        "requests": total, "workers": workers, "elapsed_s": round(elapsed, 2),
        "achieved_rps": round(total / elapsed, 2),
        "status_counts": statuses,
        "first_429_at_request": first_429_at,
        "retry_after_values": sorted(set(retry_after)),
        "latency_ms_median": round(st.median(latencies), 1) if latencies else None,
        "latency_ms_p95": round(sorted(latencies)[int(len(latencies) * 0.95) - 1], 1) if latencies else None,
        "endpoint": url,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "limits_burst.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))
    return res


def check_limits(out: Path, total: int, workers: int) -> dict:
    # cheap, credit-light endpoint; page 1 of the network pool list
    url = f"{BASE_ONCHAIN}/networks/{NETWORK}/pools"
    params = {"page": 1, "include": "dex"}
    sequential = burst(out, 20, 1, url, params)
    burst_res = burst(out, total, workers, url, params)
    combined = {"sequential_baseline": sequential, "burst": burst_res,
                "interpretation": {
                    "documented_analyst_limit": "500 calls/min [DOCUMENTED, Phase 0]",
                    "observed_429_threshold": burst_res["first_429_at_request"],
                }}
    (out / "limits_summary.json").write_text(json.dumps(combined, indent=2), encoding="utf-8")
    return combined


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Rigzy Phase 2 pre-build checks")
    ap.add_argument("--check", choices=["equivalence", "headers", "limits", "all"], default="all")
    ap.add_argument("--out", default="data/phase2/prebuild")
    ap.add_argument("--limit", type=int, default=8, help="tokens for the equivalence test")
    ap.add_argument("--burst", type=int, default=200, help="requests in the burst test")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--min-interval", type=float, default=0.2)
    args = ap.parse_args(argv)

    if not os.environ.get("COINGECKO_API_KEY", "").strip():
        print("FATAL: COINGECKO_API_KEY is not set.", file=sys.stderr)
        return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f"== phase 2 pre-build checks -> {out.resolve()}")

    if args.check in ("equivalence", "all"):
        print("\n[A] token-wide vs canonical-pool OHLCV")
        check_equivalence(out, args.limit, args.min_interval)
    if args.check in ("headers", "all"):
        print("\n[B] credit / limit headers")
        check_headers(out)
    if args.check in ("limits", "all"):
        print("\n[C] throughput / 429 ceiling")
        check_limits(out, args.burst, args.workers)

    files = sorted(p.name for p in out.iterdir() if p.is_file())
    print(f"\nwrote: {files}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
