#!/usr/bin/env python3
"""
Rigzy -- Phase 1: token resolution, discovery quality and cohort coverage.

Reads the Phase 0 findings as constraints (no historical reserve series; trades are
newest-first and expensive) and answers the Phase 1 questions with real API data:

  T1 token resolution   : mint -> all pools, pagination limits, base vs quote, canonical pool
  T2 discovery quality  : classify >=100 discovered pools into launch / major pair / duplicate / ...
  T3 coverage           : measure per-token availability of 1h/6h/24h/7d, volume, inactivity
  T4 cohort design      : deterministic rules, initial liquidity explicitly excluded
  T5 metric definitions : formulas are implemented here, so the report can quote them exactly

Design rules baked in:
  * A failed request is never a zero. Every metric carries a status:
    COMPUTED | NOT_YET_ELAPSED | GAP | UNAVAILABLE | FETCH_FAILED.
  * `reserve_in_usd` is a CURRENT snapshot and is never used as initial liquidity.
  * A new pool for an old mint is a pool event, not a token launch.

Usage:
  set -a; . ./.env; set +a
  python scripts/phase1_cohorts.py --out data/phase1 \
      --pages-new 4 --pages-top 5 --pages-trending 2 \
      --expand 15 --coverage 60 --megafilter 0
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from coingecko_spike import (ApiClient, candles_from, fnum, iso_z, parse_iso,
                             write_csv, now_utc, NETWORK)

# --------------------------------------------------------------------------- #
# major / quote asset resolution
# --------------------------------------------------------------------------- #
# Established Solana assets. A pool between two of these is a market pair, not a launch.
KNOWN_MAJORS = {
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
    "3NZ9JMVBmGAqocybic2c7LQCJScmgsAZ6vQqTDzcqmJh": "WBTC",
    "7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs": "WETH",
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So": "mSOL",
    "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn": "jitoSOL",
    "bSo13r4TkiE4KumL71LsHTPpL2euBYLFx6h9HP3piy1": "bSOL",
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263": "BONK",
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": "JUP",
    "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R": "RAY",
}
STABLE_SYMBOLS = {"USDC", "USDT", "USDG", "USDS", "PYUSD", "DAI", "FDUSD", "EURC", "USD1", "USDE"}
# Symbols of established assets that act as a quote/basis leg even when the mint is
# not in KNOWN_MAJORS (bridged variants, e.g. cbBTC). Matched case-insensitively.
MAJOR_SYMBOLS = {s.upper() for s in ("SOL", "WSOL", "USDC", "USDT", "WBTC", "CBBTC", "WETH",
                                     "MSOL", "JITOSOL", "BSOL", "BONK", "JUP", "RAY", "USD1",
                                     "USDS", "USDG", "PYUSD")}

# A pool older than this discovered via top/trending lists is an established
# market, not a newly launched token. Kept as an explicit rule, not a guess.
MAX_LAUNCH_AGE_DAYS = 30.0


def parse_pool(item: dict) -> dict:
    a = item.get("attributes") or {}
    rel = item.get("relationships") or {}
    base = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "")
    quote = (((rel.get("quote_token") or {}).get("data") or {}).get("id") or "")
    dex = (((rel.get("dex") or {}).get("data") or {}).get("id") or "")
    return {
        "pool_address": a.get("address") or str(item.get("id", "")).split("_", 1)[-1],
        "pool_id": item.get("id"),
        "name": a.get("name"),
        "base_mint": base.split("_", 1)[-1] if "_" in base else base,
        "quote_mint": quote.split("_", 1)[-1] if "_" in quote else quote,
        "dex": dex,
        "created_at": a.get("pool_created_at"),
        "reserve_usd": fnum(a.get("reserve_in_usd")),
        "volume_h24": fnum((a.get("volume_usd") or {}).get("h24")),
        "volume_h1": fnum((a.get("volume_usd") or {}).get("h1")),
        "fdv_usd": fnum(a.get("fdv_usd")),
        "base_price_usd": fnum(a.get("base_token_price_usd")),
        "quote_price_usd": fnum(a.get("quote_token_price_usd")),
        "launchpad": a.get("launchpad_details"),
    }


# --------------------------------------------------------------------------- #
# API layer (only the endpoints Phase 0 verified, plus the Phase 1 probes)
# --------------------------------------------------------------------------- #
class P1:
    def __init__(self, api: ApiClient):
        self.api = api

    def list_pools(self, kind: str, page: int) -> dict | None:
        if kind == "new":
            path, label = f"/networks/{NETWORK}/new_pools", f"new_pools:p{page}"
        elif kind == "top":
            path, label = f"/networks/{NETWORK}/pools", f"top_pools:p{page}"
        elif kind == "trending":
            path, label = f"/networks/{NETWORK}/trending_pools", f"trending:p{page}"
        else:
            raise ValueError(kind)
        return self.api.get(path, {"page": page, "include": "base_token,quote_token,dex"}, label=label)

    def megafilter(self, page: int) -> dict | None:
        return self.api.get("/pools/megafilter",
                            {"networks": NETWORK, "page": page,
                             "sort": "pool_created_at_desc",
                             "include": "base_token,quote_token,dex"},
                            label=f"megafilter:p{page}", allow_error=True)

    def token_pools(self, mint: str, page: int) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/tokens/{mint}/pools",
                            {"page": page, "include": "base_token,quote_token,dex"},
                            label=f"token_pools:{mint}:p{page}")

    def ohlcv(self, pool: str, timeframe: str, token: str, before: int,
              limit: int = 1000, include_empty: bool = True) -> dict | None:
        return self.api.get(
            f"/networks/{NETWORK}/pools/{pool}/ohlcv/{timeframe}",
            {"aggregate": 1, "limit": limit, "currency": "usd", "token": token,
             "before_timestamp": before,
             "include_empty_intervals": "true" if include_empty else None},
            label=f"ohlcv:{pool}:{timeframe}")


# --------------------------------------------------------------------------- #
# discovery
# --------------------------------------------------------------------------- #
def discover(api: P1, pages_new: int, pages_top: int, pages_trending: int,
             megafilter_pages: int) -> tuple[dict[str, dict], dict]:
    pools: dict[str, dict] = {}

    def absorb(body: dict | None, source: str) -> int:
        rows = (body or {}).get("data") or []
        for item in rows:
            p = parse_pool(item)
            if not p["pool_address"]:
                continue
            if p["pool_address"] not in pools:
                p["sources"] = [source]
                pools[p["pool_address"]] = p
            elif source not in pools[p["pool_address"]]["sources"]:
                pools[p["pool_address"]]["sources"].append(source)
        return len(rows)

    calls = 0
    raw_counts: dict[str, int] = {}
    for kind, pages, src in (("new", pages_new, "new_pools"), ("top", pages_top, "top_pools"),
                             ("trending", pages_trending, "trending")):
        n = 0
        for page in range(1, pages + 1):
            n += absorb(api.list_pools(kind, page), f"{src}:p{page}")
            calls += 1
        raw_counts[src] = n

    if megafilter_pages:
        n = 0
        for page in range(1, megafilter_pages + 1):
            body = api.megafilter(page)
            if body is None:
                break
            n += absorb(body, f"megafilter:p{page}")
            calls += 1
        raw_counts["megafilter"] = n

    return pools, {"calls": calls, "raw_rows_per_source": raw_counts, "unique_pools": len(pools)}


# --------------------------------------------------------------------------- #
# classification + dedupe
# --------------------------------------------------------------------------- #
def is_stable_symbol(sym: str) -> bool:
    s = (sym or "").strip().upper()
    if not s:
        return False
    if s in STABLE_SYMBOLS:
        return True
    return s.startswith("USD") and len(s) <= 6


def build_major_index(pools: dict[str, dict], symbols: dict[str, str]) -> tuple[dict[str, str], dict[str, int]]:
    """
    Major = known mint, known major/stable symbol, or a mint that shows up as the
    quote leg in >=3 discovered pools. The quote-frequency rule is a heuristic.
    """
    majors = dict(KNOWN_MAJORS)
    for mint, sym in symbols.items():
        if (sym or "").strip().upper() in MAJOR_SYMBOLS or is_stable_symbol(sym):
            majors.setdefault(mint, (sym or "").strip().upper())
    quote_freq: dict[str, int] = {}
    for p in pools.values():
        q = p["quote_mint"]
        if q:
            quote_freq[q] = quote_freq.get(q, 0) + 1
    for mint, count in quote_freq.items():
        if count >= 3 and mint not in majors:
            majors[mint] = f"QUOTE_ASSET_{mint[:4]}"
    return majors, quote_freq


def classify(pools: dict[str, dict], majors: dict[str, str]) -> dict:
    """Assign launched mint, structural category, and duplicate relationships."""
    ref = now_utc()
    for p in pools.values():
        created = parse_iso(p["created_at"])
        p["age_days"] = round((ref - created).total_seconds() / 86400, 4) if created else None
        p["base_major"] = p["base_mint"] in majors
        p["quote_major"] = p["quote_mint"] in majors

        if p["base_major"] and p["quote_major"]:
            p["launched_mint"] = None
            p["direction"] = "none"
            p["category"] = "major_asset_pair"
            p["exclusion_reason"] = "both_sides_major"
        else:
            if p["base_major"]:
                p["launched_mint"] = p["quote_mint"]
                p["direction"] = "quote"
            else:
                p["launched_mint"] = p["base_mint"]
                p["direction"] = "base"
                if not p["quote_major"]:
                    p["note_no_major_quote"] = "quote_asset_not_recognised"
            p["category"] = "candidate"

        if p["reserve_usd"] is None and p["volume_h24"] is None and p["category"] == "candidate":
            p["category"] = "insufficient_data"
            p["exclusion_reason"] = "no_reserve_or_volume_fields"

        # A pool this old surfaced by top/trending lists is an established market,
        # not a fresh launch event. (It is still a valid *historical* cohort member,
        # just not a discovery hit.)
        if (p["category"] == "candidate" and p["age_days"] is not None
                and p["age_days"] > MAX_LAUNCH_AGE_DAYS):
            p["category"] = "other_exclusion"
            p["exclusion_reason"] = "pool_older_than_30d_top_list_pool"

    # group by launched mint
    groups: dict[str, list[dict]] = {}
    for p in pools.values():
        if p.get("launched_mint"):
            groups.setdefault(p["launched_mint"], []).append(p)

    for mint, members in groups.items():
        dated = [m for m in members if parse_iso(m["created_at"])]
        dated.sort(key=lambda m: (parse_iso(m["created_at"]),
                                  -(m["volume_h24"] or 0), m["pool_address"]))
        launch_dt = parse_iso(dated[0]["created_at"]) if dated else None
        canonical = dated[0]["pool_address"] if dated else None
        for m in members:
            c = parse_iso(m["created_at"])
            m["launch_group_id"] = mint
            m["canonical_pool"] = canonical
            if m["pool_address"] == canonical:
                m["duplicate_kind"] = ""
                continue
            if c and launch_dt and (c - launch_dt) <= timedelta(hours=24):
                m["duplicate_kind"] = "sibling_same_launch"
            else:
                m["duplicate_kind"] = "later_pool_existing_token"
            m["category"] = "duplicate_pool"
            m["exclusion_reason"] = m["duplicate_kind"]
            m["duplicate_of_pool"] = canonical

    summary: dict[str, int] = {}
    for p in pools.values():
        summary[p["category"]] = summary.get(p["category"], 0) + 1
    return {"by_category": summary, "groups": groups}


# --------------------------------------------------------------------------- #
# coverage measurement
# --------------------------------------------------------------------------- #
def hour_floor(epoch: float) -> int:
    return int(epoch // 3600 * 3600)


def candle_at(candles: list[list[float]], target: float) -> list[float] | None:
    """Candle whose bucket contains `target` (hourly series)."""
    for c in candles:
        if c[0] <= target < c[0] + 3600:
            return c
    return None


def measure_token(api: P1, tok: dict, args) -> dict:
    pool = tok["canonical_pool"]
    created = parse_iso(tok["created_at"])
    row: dict = {
        "launched_mint": tok["launched_mint"],
        "symbol": tok.get("symbol") or "",
        "canonical_pool": pool,
        "created_at": tok["created_at"],
        "age_days": tok["age_days"],
        "dex": tok.get("dex"),
        "quote_mint": tok.get("quote_mint"),
        "launchpad_completed": (tok.get("launchpad") or {}).get("completed"),
    }
    if created is None:
        row["data_state"] = "UNAVAILABLE_CREATION_TS"
        return row

    ce = int(created.timestamp())
    now_epoch = int(now_utc().timestamp())
    token_param = tok["launched_mint"] or "base"
    # A before_timestamp in the future does not clamp sanely -- it returns a
    # recency-biased slice. Always cap the window at "now".
    before_h = int(min(created + timedelta(days=8), now_utc()).timestamp())
    before_d = int(min(created + timedelta(days=9), now_utc()).timestamp())

    h_body = api.ohlcv(pool, "hour", token_param, before_h, include_empty=True)
    d_body = api.ohlcv(pool, "day", token_param, before_d, include_empty=True)
    hourly = sorted(candles_from(h_body), key=lambda c: c[0])
    daily = sorted(candles_from(d_body), key=lambda c: c[0])

    row["hour_candles"] = len(hourly)
    row["day_candles"] = len(daily)
    row["hour_fetch_ok"] = h_body is not None
    row["day_fetch_ok"] = d_body is not None

    # window must start at/after creation; drop anything earlier
    hourly = [c for c in hourly if c[0] >= hour_floor(ce) - 3600]
    daily = [c for c in daily if c[0] >= ce - 86400]

    age_h = tok["age_days"] * 24

    if not hourly:
        row["data_state"] = "UNAVAILABLE_COVERAGE" if h_body is None else "EMPTY_SERIES"
        for m in ("price_1h", "price_6h", "price_24h", "price_7d", "inactivity_24h"):
            row[f"{m}_status"] = "UNAVAILABLE"
            row[f"{m}_value"] = ""
        row["volume_decay_status"] = "UNAVAILABLE"
        row["volume_decay_value"] = ""
        return row

    active_hours = sum(1 for c in hourly if c[5] > 0)
    row["data_state"] = "OBSERVED_NO_ACTIVITY" if active_hours == 0 else "OBSERVED_ACTIVITY"

    entry = hourly[0][1]          # open of the first candle at/after creation
    row["entry_price_usd"] = entry

    for name, hours in (("price_1h", 1), ("price_6h", 6), ("price_24h", 24), ("price_7d", 168)):
        # +1h: the horizon bucket must be closed, otherwise "GAP" just means
        # "the current incomplete hour", which is not a data problem.
        if age_h < hours + 1:
            row[f"{name}_status"] = "NOT_YET_ELAPSED"
            row[f"{name}_value"] = ""
            continue
        target = candle_at(hourly, ce + hours * 3600)
        if target is None:
            row[f"{name}_status"] = "GAP"
            row[f"{name}_value"] = ""
            continue
        px = target[4]
        row[f"{name}_status"] = "COMPUTED"
        row[f"{name}_value"] = round((px / entry - 1) * 100, 4) if entry else ""

    # inactivity over the first 24h: share of hourly buckets with volume == 0.
    # Buckets are aligned to the hour, so the creation hour is partial by design.
    window_end = min(ce + 86400, now_epoch)
    start_bucket = hour_floor(ce)
    expected = max(0, int((window_end - start_bucket) / 3600))
    window = [c for c in hourly if start_bucket <= c[0] < window_end]
    row["inactivity_24h_hours_observed"] = len(window)
    row["inactivity_24h_hours_expected"] = expected
    if expected < 12:
        row["inactivity_24h_status"] = "INSUFFICIENT_WINDOW"
        row["inactivity_24h_value"] = ""
    elif len(window) < expected * 0.9:
        row["inactivity_24h_status"] = "GAP"
        row["inactivity_24h_value"] = ""
    else:
        zero = sum(1 for c in window if c[5] == 0)
        row["inactivity_24h_status"] = "COMPUTED"
        row["inactivity_24h_value"] = round(zero / len(window), 4)

    # volume decay on daily candles
    day0 = int(created.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() // 86400)
    by_day = {int(c[0] // 86400): c[5] for c in daily}
    v0, v1, v7 = by_day.get(day0), by_day.get(day0 + 1), by_day.get(day0 + 7)
    row["volume_day0_partial_usd"] = v0
    row["volume_day1_usd"] = v1
    row["volume_day7_usd"] = v7
    if tok["age_days"] is None or tok["age_days"] < 8:
        row["volume_decay_status"] = "NOT_YET_ELAPSED"
        row["volume_decay_value"] = ""
    elif v1 is None or v7 is None:
        row["volume_decay_status"] = "GAP"
        row["volume_decay_value"] = ""
    elif v1 <= 0:
        row["volume_decay_status"] = "NOT_COMPUTABLE_NO_DAY1_VOLUME"
        row["volume_decay_value"] = ""
    else:
        row["volume_decay_status"] = "COMPUTED"
        row["volume_decay_value"] = round(v7 / v1, 4)

    return row


# --------------------------------------------------------------------------- #
# token -> pools expansion (recall / undercount measurement)
# --------------------------------------------------------------------------- #
def expand_sample(api: P1, tokens: list[dict], n: int, max_pages: int) -> tuple[list[dict], dict]:
    """
    Compare `tokens/{mint}/pools` against what discovery already had, to measure
    how many pools per token exist and whether discovery misses the launch pool.
    """
    ordered = sorted(tokens, key=lambda t: t["age_days"] if t["age_days"] is not None else 0)
    picks: list[dict] = []
    if ordered:
        step = max(1, len(ordered) // n)
        picks = ordered[::step][:n]

    rows: list[dict] = []
    stats = {"sampled": 0, "page_capped": 0, "discovered_earlier_pool": 0,
             "pools_seen_total": 0, "multi_pool_tokens": 0}
    for tok in picks:
        mint = tok["launched_mint"]
        pools: list[dict] = []
        pages = 0
        capped = False
        for page in range(1, max_pages + 1):
            body = api.token_pools(mint, page)
            pages += 1
            if body is None:
                break
            batch = [parse_pool(i) for i in (body.get("data") or [])]
            pools.extend(batch)
            if len(batch) < 20:
                break
            capped = True
        if not pools:
            continue
        created = [parse_iso(p["created_at"]) for p in pools if parse_iso(p["created_at"])]
        earliest = min(created) if created else None
        ours = parse_iso(tok["created_at"])
        missed_earlier = bool(earliest and ours and earliest < ours - timedelta(minutes=1))
        earliest_pool = min((p for p in pools if parse_iso(p["created_at"])),
                            key=lambda p: parse_iso(p["created_at"]), default=None)
        rows.append({
            "launched_mint": mint,
            "symbol": tok.get("symbol", ""),
            "discovered_pools": sum(1 for p in pools if p["pool_address"] == tok["canonical_pool"]),
            "pools_returned": len(pools),
            "pages_fetched": pages,
            "page_capped": capped,
            "earliest_created_at": iso_z(earliest) if earliest else None,
            "earliest_pool_address": earliest_pool["pool_address"] if earliest_pool else None,
            "earliest_pool_dex": earliest_pool["dex"] if earliest_pool else None,
            "canonical_pool": tok["canonical_pool"],
            "canonical_created_at": tok["created_at"],
            "discovery_missed_earlier_pool": missed_earlier,
            "hours_between": round((ours - earliest).total_seconds() / 3600, 2)
                             if (earliest and ours) else None,
            "dexes": ",".join(sorted({p["dex"] for p in pools if p["dex"]})),
        })
        stats["sampled"] += 1
        stats["page_capped"] += 1 if capped else 0
        stats["discovered_earlier_pool"] += 1 if missed_earlier else 0
        stats["pools_seen_total"] += len(pools)
        stats["multi_pool_tokens"] += 1 if len(pools) > 1 else 0
    return rows, stats


# --------------------------------------------------------------------------- #
# summary
# --------------------------------------------------------------------------- #
def metric_coverage(rows: list[dict]) -> dict:
    metrics = ["price_1h", "price_6h", "price_24h", "price_7d", "volume_decay", "inactivity_24h"]
    out: dict = {}
    for m in metrics:
        statuses: dict[str, int] = {}
        for r in rows:
            s = r.get(f"{m}_status") or "MISSING"
            statuses[s] = statuses.get(s, 0) + 1
        eligible = sum(v for k, v in statuses.items()
                       if k not in ("NOT_YET_ELAPSED", "INSUFFICIENT_WINDOW"))
        computed = statuses.get("COMPUTED", 0)
        out[m] = {
            "rows": len(rows),
            "computed": computed,
            "not_yet_elapsed": statuses.get("NOT_YET_ELAPSED", 0),
            "eligible_denominator": eligible,
            "coverage_pct_of_eligible": round(100 * computed / eligible, 1) if eligible else None,
            "statuses": statuses,
        }
    return out


def stratified(tokens: list[dict], n: int) -> list[dict]:
    """Spread the coverage sample across age bands so 7d metrics have a denominator."""
    bands = [("lt_1d", 0, 1), ("1_3d", 1, 3), ("3_7d", 3, 7), ("7_30d", 7, 30), ("gt_30d", 30, 1e9)]
    buckets: list[list[dict]] = []
    for _, lo, hi in bands:
        buckets.append([t for t in tokens if t["age_days"] is not None and lo <= t["age_days"] < hi])
    picked: list[dict] = []
    taken: set[str] = set()
    idx = 0
    while len(picked) < n and any(b for b in buckets):
        b = buckets[idx % len(buckets)]
        if b:
            t = b.pop(0)
            if t["canonical_pool"] not in taken:
                picked.append(t)
                taken.add(t["canonical_pool"])
        idx += 1
        if idx > 5000:
            break
    return picked


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Rigzy Phase 1 cohort validation")
    ap.add_argument("--out", default="data/phase1")
    ap.add_argument("--pages-new", type=int, default=4)
    ap.add_argument("--pages-top", type=int, default=5)
    ap.add_argument("--pages-trending", type=int, default=2)
    ap.add_argument("--megafilter", type=int, default=0,
                    help="megafilter pages to include in discovery (0 = off unless probe verified)")
    ap.add_argument("--expand", type=int, default=15, help="mints sampled for token->pools expansion")
    ap.add_argument("--expand-pages", type=int, default=3)
    ap.add_argument("--coverage", type=int, default=60, help="max tokens measured for coverage")
    ap.add_argument("--min-interval", type=float, default=0.28)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args(argv)

    if not os.environ.get("COINGECKO_API_KEY", "").strip():
        print("FATAL: COINGECKO_API_KEY is not set.", file=sys.stderr)
        return 2

    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    started = now_utc()
    api = ApiClient(backend="coingecko", tier="pro", min_interval=args.min_interval,
                    max_requests=0, out_dir=out)
    p1 = P1(api)

    print(f"discovery: new={args.pages_new}p top={args.pages_top}p trending={args.pages_trending}p "
          f"megafilter={args.megafilter}p")
    pools, disc_meta = discover(p1, args.pages_new, args.pages_top, args.pages_trending,
                                args.megafilter)
    print(f"  {disc_meta}")
    if len(pools) < 100:
        print(f"  WARNING: only {len(pools)} unique pools discovered")

    # symbol lookup from pool names ("SYM / QUOTE")
    symbols: dict[str, str] = {}
    for p in pools.values():
        if p.get("name") and " / " in p["name"]:
            sym = p["name"].split(" / ")[0].strip()
            symbols.setdefault(p["base_mint"], sym)
            symbols.setdefault(p["quote_mint"], p["name"].split(" / ")[1].strip())

    majors, quote_freq = build_major_index(pools, symbols)
    cls = classify(pools, majors)
    print(f"  categories: {cls['by_category']}  launch groups: {len(cls['groups'])}")

    # canonical tokens (one per launch group, from the canonical pool)
    tokens: list[dict] = []
    for mint, members in cls["groups"].items():
        canonical = next((m for m in members if m["pool_address"] == m.get("canonical_pool")), None)
        if canonical is None or canonical["category"] != "candidate":
            continue
        canonical["symbol"] = symbols.get(mint, "")
        tokens.append(canonical)
    tokens.sort(key=lambda t: t["age_days"] if t["age_days"] is not None else 0)
    print(f"  canonical launch tokens: {len(tokens)}")

    # ---- expansion sample, then correct any launch pool discovery missed
    exp_rows, exp_stats = expand_sample(p1, tokens, args.expand, args.expand_pages)
    print(f"  expansion: {exp_stats}")
    corrections = []
    by_mint = {t["launched_mint"]: t for t in tokens}
    for row in exp_rows:
        tok = by_mint.get(row["launched_mint"])
        if not tok or not row.get("earliest_created_at"):
            continue
        gap_h = row.get("hours_between")
        if row.get("earliest_pool_address") and gap_h and gap_h > 1.0:
            old_pool = tok["canonical_pool"]
            tok["corrected_from_pool"] = old_pool
            tok["canonical_pool"] = row["earliest_pool_address"]
            tok["created_at"] = row["earliest_created_at"]
            created = parse_iso(tok["created_at"])
            tok["age_days"] = round((now_utc() - created).total_seconds() / 86400, 4) if created else tok["age_days"]
            old = pools.get(old_pool)
            if old:
                old["category"] = "duplicate_pool"
                old["exclusion_reason"] = "earlier_pool_exists_outside_discovery"
                old["duplicate_kind"] = "later_pool_existing_token"
                old["duplicate_of_pool"] = row["earliest_pool_address"]
            corrections.append({"mint": row["launched_mint"], "discovered_pool": old_pool,
                                "true_launch_pool": row["earliest_pool_address"],
                                "hours_late": gap_h})
    if corrections:
        cats: dict[str, int] = {}
        for p in pools.values():
            cats[p["category"]] = cats.get(p["category"], 0) + 1
        cls["by_category"] = cats
        print(f"  launch-pool corrections: {len(corrections)} -> categories {cats}")

    # ---- coverage (age-stratified so 7d has a denominator)
    measured: list[dict] = []
    # mature pools first (7d/volume-decay need >=8d of history), then fill by band
    mature = [t for t in tokens if (t["age_days"] or 0) >= 1.0]
    young = [t for t in tokens if (t["age_days"] or 0) < 1.0]
    coverage_pick = mature[: args.coverage]
    if len(coverage_pick) < args.coverage:
        coverage_pick += stratified(young, args.coverage - len(coverage_pick))
    for i, tok in enumerate(coverage_pick, 1):
        print(f"  [{i}/{min(len(tokens), args.coverage)}] {tok['symbol'] or tok['launched_mint'][:8]} "
              f"age={tok['age_days']:.2f}d")
        measured.append(measure_token(p1, tok, args))

    cov = metric_coverage(measured)
    print(json.dumps(cov, indent=2))

    # ---- write outputs
    cand_rows = []
    for p in pools.values():
        cand_rows.append({
            "pool_address": p["pool_address"],
            "name": p.get("name"),
            "dex": p.get("dex"),
            "created_at": p.get("created_at"),
            "age_days": p.get("age_days"),
            "base_mint": p.get("base_mint"),
            "quote_mint": p.get("quote_mint"),
            "base_is_major": p.get("base_major"),
            "quote_is_major": p.get("quote_major"),
            "launched_mint": p.get("launched_mint"),
            "direction": p.get("direction"),
            "reserve_usd_current": p.get("reserve_usd"),
            "volume_h24_usd": p.get("volume_h24"),
            "category": p.get("category"),
            "exclusion_reason": p.get("exclusion_reason"),
            "age_band": ("<1d" if (p.get("age_days") or 0) < 1 else
                         "1-3d" if (p.get("age_days") or 0) < 3 else
                         "3-7d" if (p.get("age_days") or 0) < 7 else
                         "7-30d" if (p.get("age_days") or 0) < 30 else ">30d"),
            "duplicate_kind": p.get("duplicate_kind"),
            "duplicate_of_pool": p.get("duplicate_of_pool"),
            "canonical_pool": p.get("canonical_pool"),
            "launch_group_id": p.get("launch_group_id"),
            "discovery_sources": ",".join(p.get("sources") or []),
            "launchpad_completed": (p.get("launchpad") or {}).get("completed"),
        })
    write_csv(out / "candidates.csv", cand_rows)

    group_rows = []
    for mint, members in cls["groups"].items():
        dated = [m for m in members if parse_iso(m["created_at"])]
        dated.sort(key=lambda m: parse_iso(m["created_at"]))
        group_rows.append({
            "launched_mint": mint,
            "symbol": symbols.get(mint, ""),
            "pools_discovered": len(members),
            "earliest_created_at": dated[0]["created_at"] if dated else None,
            "canonical_pool": dated[0]["pool_address"] if dated else None,
            "sibling_pools_24h": sum(1 for m in members if m.get("duplicate_kind") == "sibling_same_launch"),
            "later_pools": sum(1 for m in members if m.get("duplicate_kind") == "later_pool_existing_token"),
            "dexes": ",".join(sorted({m["dex"] for m in members if m["dex"]})),
            "current_reserve_usd": dated[0]["reserve_usd"] if dated else None,
        })
    write_csv(out / "dedupe_groups.csv", group_rows)
    write_csv(out / "token_expansion.csv", exp_rows)
    write_csv(out / "coverage.csv", measured)

    # sanitized samples
    sample = list(pools.values())[:2]
    (out / "raw" / "sample_candidates.json").write_text(
        json.dumps(sample, indent=2, ensure_ascii=False)[:40000], encoding="utf-8")

    manifest = {
        "generated_at": iso_z(now_utc()),
        "duration_seconds": round((now_utc() - started).total_seconds(), 1),
        "args": vars(args),
        "requests_made": api.requests_made,
        "status_counts": {str(s): sum(1 for e in api.ledger if e.get("status") == s)
                          for s in {e.get("status") for e in api.ledger}},
        "error_count": len(api.errors),
        "errors": [{"label": e.get("label"), "status": e.get("status"),
                    "body": (e.get("body") or "")[:200]} for e in api.errors[:15]],
        "discovery": disc_meta,
        "categories": cls["by_category"],
        "launch_groups": len(cls["groups"]),
        "canonical_tokens": len(tokens),
        "expansion": exp_stats,
        "coverage_tokens_measured": len(measured),
        "coverage_age_bands": {
            b: sum(1 for r in measured if (r.get("age_days") or 0) >= lo and (r.get("age_days") or 0) < hi)
            for b, lo, hi in (("lt_1d", 0, 1), ("1_3d", 1, 3), ("3_7d", 3, 7),
                              ("7_30d", 7, 30), ("gt_30d", 30, 1e9))},
        "launch_pool_corrections": corrections,
        "metric_coverage": cov,
        "majors_recognised": len(majors),
        "quote_frequency_rule_applied": {m: c for m, c in quote_freq.items() if c >= 3},
        "data_state_counts": {s: sum(1 for r in measured if r.get("data_state") == s)
                              for s in {r.get("data_state") for r in measured}},
    }
    (out / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with (out / "requests.jsonl").open("w", encoding="utf-8") as fh:
        for e in api.ledger:
            fh.write(json.dumps({**e, "path": e["path"]}, ensure_ascii=False) + "\n")

    print(f"\nrequests={api.requests_made} status={manifest['status_counts']} "
          f"errors={len(api.errors)}\nwrote {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
