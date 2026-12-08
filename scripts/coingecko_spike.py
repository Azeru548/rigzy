#!/usr/bin/env python3
"""
Rigzy -- Phase 0 data feasibility spike for CoinGecko Onchain (GeckoTerminal) API.

Purpose
-------
Answer, with real API responses, whether CoinGecko's onchain DEX data can support
reliable Solana token-launch performance cohorts (1h/6h/24h/7d price change,
volume/activity/liquidity retention, buy/sell, pool inactivity).

This is an isolated experiment. It writes only to a local output directory. It has
no database, no product code, no scoring engine.

Backends
--------
  --backend coingecko   Keyed API. Reads COINGECKO_API_KEY from the environment.
                        --tier pro  -> https://pro-api.coingecko.com/api/v3/onchain
                                       header x-cg-pro-api-key
                        --tier demo -> https://api.coingecko.com/api/v3/onchain
                                       header x-cg-demo-api-key
  --backend public      Keyless public mirror of the same GeckoTerminal data
                        (https://api.geckoterminal.com/api/v2). No key needed.
                        Useful for schema/coverage verification before a paid key
                        exists. Analyst-only fields are absent here by definition.

The API key is never printed, logged, or written to disk. Any recorded URL is
passed through _sanitize_url() before it touches a file.

Usage
-----
  python scripts/coingecko_spike.py --backend public --pools 12
  COINGECKO_API_KEY=... python scripts/coingecko_spike.py --backend coingecko --tier pro --pools 12
  COINGECKO_API_KEY=... python scripts/coingecko_spike.py --backend coingecko --tier pro \
      --pools 12 --analyst --max-requests 400

Stdlib + requests only.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

try:
    import requests
except ImportError:  # pragma: no cover
    print("FATAL: 'requests' is required (pip install requests).", file=sys.stderr)
    raise SystemExit(2)

NETWORK = "solana"
USER_AGENT = "rigzy-phase0-feasibility/1.0"

PLAN_LIMITS = {
    # name: (min seconds between calls, monthly call credits, documented rate/min)
    "pro": (0.15, 500_000, 500),
    "demo": (0.75, 10_000, 100),
    "public": (2.10, None, 30),
}


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    txt = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(txt).astimezone(timezone.utc)
    except ValueError:
        return None


def fnum(value: Any) -> float | None:
    if value in (None, "", "null"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sanitize_url(url: str) -> str:
    """Drop any credential-bearing query params before a URL is recorded."""
    parts = urlsplit(url)
    secret_keys = {"x_cg_pro_api_key", "x_cg_demo_api_key", "api_key", "apikey", "key"}
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in secret_keys]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    names = fieldnames or sorted({k for row in rows for k in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=names, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in names})


# --------------------------------------------------------------------------- #
# API client with a request ledger and rate limiting
# --------------------------------------------------------------------------- #
@dataclass
class ApiClient:
    backend: str
    tier: str
    min_interval: float
    max_requests: int
    out_dir: Path
    timeout: float = 30.0

    base_url: str = ""
    headers: dict = field(default_factory=dict)
    key_present: bool = False

    requests_made: int = 0
    errors: list = field(default_factory=list)
    ledger: list = field(default_factory=list)
    _last_call: float = 0.0

    def __post_init__(self) -> None:
        if self.backend == "coingecko":
            if self.tier == "pro":
                self.base_url = "https://pro-api.coingecko.com/api/v3/onchain"
                key = os.environ.get("COINGECKO_API_KEY", "").strip()
                self.headers = {"x-cg-pro-api-key": key, "Accept": "application/json"}
            else:
                self.base_url = "https://api.coingecko.com/api/v3/onchain"
                key = os.environ.get("COINGECKO_API_KEY", "").strip()
                self.headers = {"x-cg-demo-api-key": key, "Accept": "application/json"}
            self.key_present = bool(key)
        else:
            self.base_url = "https://api.geckoterminal.com/api/v2"
            self.headers = {"Accept": "application/json"}
            self.key_present = False
        self.headers["User-Agent"] = USER_AGENT

    # -- rate limiting ----------------------------------------------------- #
    def _throttle(self) -> None:
        delta = time.monotonic() - self._last_call
        if delta < self.min_interval:
            time.sleep(self.min_interval - delta)
        self._last_call = time.monotonic()

    def budget_left(self) -> bool:
        return self.max_requests <= 0 or self.requests_made < self.max_requests

    # -- request ----------------------------------------------------------- #
    def get(self, path: str, params: dict | None = None, label: str = "",
            allow_error: bool = False) -> dict | None:
        if not self.budget_left():
            self.errors.append({"label": label, "error": "request_budget_exhausted", "path": path})
            return None

        params = {k: v for k, v in (params or {}).items() if v is not None}
        url = f"{self.base_url}{path}"
        attempt = 0
        while True:
            attempt += 1
            self._throttle()
            started = time.monotonic()
            status = None
            body: Any = None
            err = None
            try:
                resp = requests.get(url, params=params, headers=self.headers, timeout=self.timeout)
                status = resp.status_code
                try:
                    body = resp.json()
                except ValueError:
                    body = {"_raw": resp.text[:500]}
                if status == 429:
                    wait = float(resp.headers.get("Retry-After", 30) or 30)
                    if attempt <= 3:
                        time.sleep(min(wait, 60))
                        continue
            except requests.RequestException as exc:  # network level
                err = f"{type(exc).__name__}: {exc}"
                if attempt <= 2:
                    time.sleep(2 * attempt)
                    continue

            self.requests_made += 1
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            count = None
            if isinstance(body, dict):
                data = body.get("data")
                if isinstance(data, list):
                    count = len(data)
                elif isinstance(data, dict):
                    count = 1
            entry = {
                "ts": iso_z(now_utc()),
                "label": label,
                "path": path,
                "params": params,
                "status": status,
                "elapsed_ms": elapsed_ms,
                "items": count,
                "error": err,
            }
            self.ledger.append(entry)
            if err or (status is not None and status >= 400):
                snippet = ""
                if isinstance(body, dict):
                    snippet = json.dumps(body.get("error") or body, ensure_ascii=False)[:300]
                self.errors.append({**entry, "body": snippet})
                if allow_error or status in (400, 401, 403):
                    return None if status is None or status >= 400 else body
            return body if isinstance(body, dict) else None


# --------------------------------------------------------------------------- #
# endpoint layer (keeps the documented paths in exactly one place)
# --------------------------------------------------------------------------- #
class Onchain:
    """
    Every method maps 1:1 to a documented CoinGecko Onchain path.
    The public backend differs only in base URL (no /onchain prefix, no
    /networks/{net} prefix differences -- paths are otherwise identical).
    """

    def __init__(self, api: ApiClient):
        self.api = api

    def _p(self, path: str) -> str:
        return path

    def networks(self) -> dict | None:
        return self.api.get(self._p("/networks"), {"page": 1}, label="networks")

    def new_pools(self, page: int = 1) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/new_pools",
                            {"page": page, "include": "base_token,quote_token,dex"},
                            label=f"new_pools:p{page}")

    def top_pools(self, page: int = 1) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/pools",
                            {"page": page, "include": "base_token,quote_token,dex"},
                            label=f"top_pools:p{page}")

    def trending_pools(self, page: int = 1) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/trending_pools",
                            {"page": page, "include": "base_token,quote_token,dex"},
                            label=f"trending_pools:p{page}")

    def pool(self, address: str) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/pools/{address}",
                            {"include": "base_token,quote_token,dex"},
                            label=f"pool:{address}")

    def token_pools(self, token_address: str, page: int = 1) -> dict | None:
        return self.api.get(f"/networks/{NETWORK}/tokens/{token_address}/pools",
                            {"page": page, "include": "base_token,quote_token,dex"},
                            label=f"token_pools:{token_address}:p{page}")

    def ohlcv(self, address: str, timeframe: str, aggregate: int = 1, limit: int = 1000,
              before_timestamp: int | None = None, include_empty: bool = False) -> dict | None:
        return self.api.get(
            f"/networks/{NETWORK}/pools/{address}/ohlcv/{timeframe}",
            {"aggregate": aggregate, "limit": limit, "currency": "usd",
             "token": "base", "before_timestamp": before_timestamp,
             "include_empty_intervals": "true" if include_empty else None},
            label=f"ohlcv:{address}:{timeframe}:agg{aggregate}",
        )

    def trades(self, address: str, trading_period: str | None = None,
               per_page: int = 300, cursor: str | None = None) -> dict | None:
        params = {"trade_volume_in_usd_greater_than": 0, "token": "base",
                  "per_page": per_page, "cursor": cursor}
        if trading_period:
            params["trading_period"] = trading_period
        return self.api.get(f"/networks/{NETWORK}/pools/{address}/trades", params,
                            label=f"trades:{address}")

    def trades_range(self, address: str, frm: str, to: str,
                     per_page: int = 300, cursor: str | None = None) -> dict | None:
        """Analyst+ only. from/to required, window <= 30 days."""
        return self.api.get(f"/networks/{NETWORK}/pools/{address}/trades/range",
                            {"from": frm, "to": to, "per_page": per_page, "cursor": cursor},
                            label=f"trades_range:{address}:{frm}..{to}", allow_error=True)

    def liquidity_events(self, address: str, per_page: int = 50,
                         cursor: str | None = None) -> dict | None:
        """Analyst+ only. Documented as available from May 2026 onwards."""
        return self.api.get(f"/networks/{NETWORK}/pools/{address}/liquidity_events",
                            {"per_page": per_page, "cursor": cursor},
                            label=f"liquidity_events:{address}", allow_error=True)


# --------------------------------------------------------------------------- #
# discovery + stratified selection
# --------------------------------------------------------------------------- #
AGE_BUCKETS = [
    ("lt_1d", 0, 1),
    ("1_3d", 1, 3),
    ("3_7d", 3, 7),
    ("7_30d", 7, 30),
    ("gt_30d", 30, 10_000),
]


def age_days(created: datetime | None, ref: datetime) -> float | None:
    if created is None:
        return None
    return (ref - created).total_seconds() / 86400.0


def bucket_for(age: float | None) -> str:
    if age is None:
        return "unknown"
    for name, lo, hi in AGE_BUCKETS:
        if lo <= age < hi:
            return name
    return "unknown"


def flatten_pool(item: dict) -> dict:
    a = item.get("attributes", {}) or {}
    rel = item.get("relationships", {}) or {}
    base_addr = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
    quote_addr = ((rel.get("quote_token") or {}).get("data") or {}).get("id") or ""
    dex = ((rel.get("dex") or {}).get("data") or {}).get("id") or ""
    return {
        "address": a.get("address") or item.get("id", "").split("_", 1)[-1],
        "pool_id": item.get("id", ""),
        "name": a.get("name", ""),
        "dex": dex,
        "base_token_address": base_addr.split("_", 1)[-1] if "_" in base_addr else base_addr,
        "quote_token_address": quote_addr.split("_", 1)[-1] if "_" in quote_addr else quote_addr,
        "pool_created_at": a.get("pool_created_at"),
        "reserve_in_usd": fnum(a.get("reserve_in_usd")),
        "volume_h24": fnum((a.get("volume_usd") or {}).get("h24")),
        "volume_h1": fnum((a.get("volume_usd") or {}).get("h1")),
        "tx_h24": (a.get("transactions") or {}).get("h24", {}).get("buys"),
        "fdv_usd": fnum(a.get("fdv_usd")),
        "base_price_usd": fnum(a.get("base_token_price_usd")),
        "launchpad": a.get("launchpad_details"),
    }


def discover(api: Onchain, pages_new: int, pages_top: int, want_trending: bool,
             max_calls: int) -> tuple[dict[str, dict], dict]:
    """Union of new_pools (48h window), top pools and trending pools."""
    pools: dict[str, dict] = {}
    sources: dict[str, list[str]] = {}
    calls = 0

    def absorb(body: dict | None, source: str) -> None:
        if not body:
            return
        for item in body.get("data", []) or []:
            flat = flatten_pool(item)
            if not flat["address"]:
                continue
            pools.setdefault(flat["address"], flat)
            sources.setdefault(flat["address"], [])
            if source not in sources[flat["address"]]:
                sources[flat["address"]].append(source)

    for page in range(1, pages_new + 1):
        if calls >= max_calls:
            break
        absorb(api.new_pools(page), f"new_pools_p{page}")
        calls += 1
    for page in range(1, pages_top + 1):
        if calls >= max_calls:
            break
        absorb(api.top_pools(page), f"top_pools_p{page}")
        calls += 1
    if want_trending and calls < max_calls:
        absorb(api.trending_pools(1), "trending_pools_p1")
        calls += 1

    for addr, src in sources.items():
        pools[addr]["discovery_sources"] = ",".join(src)
    return pools, {"discovery_calls": calls, "pools_seen": len(pools)}


def select_pools(pools: dict[str, dict], ref: datetime, n: int, seed: int = 7) -> list[dict]:
    """
    Stratified by pool age so the sample is not all 6-hour-old pools.
    Within a bucket, prefer pools with real liquidity and volume (they can
    actually exercise the metrics), then randomise deterministically.
    """
    rng = random.Random(seed)
    for p in pools.values():
        created = parse_iso(p.get("pool_created_at"))
        p["age_days"] = round(age_days(created, ref) or -1, 3)
        p["age_bucket"] = bucket_for(age_days(created, ref))

    by_bucket: dict[str, list[dict]] = {name: [] for name, _, _ in AGE_BUCKETS}
    for p in pools.values():
        by_bucket.setdefault(p["age_bucket"], []).append(p)

    for name, items in by_bucket.items():
        rng.shuffle(items)
        items.sort(key=lambda p: (
            0 if (p.get("reserve_in_usd") or 0) >= 5000 else 1,
            0 if (p.get("volume_h24") or 0) >= 1000 else 1,
        ))

    chosen: list[dict] = []
    # round-robin across buckets so every age band is represented
    cursor = 0
    while len(chosen) < n and any(by_bucket[name] for name, _, _ in AGE_BUCKETS):
        name = AGE_BUCKETS[cursor % len(AGE_BUCKETS)][0]
        if by_bucket.get(name):
            chosen.append(by_bucket[name].pop(0))
        cursor += 1
        if cursor > 200:
            break

    for idx, p in enumerate(chosen):
        p["sample_index"] = idx
    return chosen


# --------------------------------------------------------------------------- #
# per-pool collection
# --------------------------------------------------------------------------- #
def candles_from(body: dict | None) -> list[list[float]]:
    try:
        raw = body["data"]["attributes"]["ohlcv_list"]
    except (KeyError, TypeError):
        return []
    out = []
    for row in raw:
        if isinstance(row, list) and len(row) >= 6:
            out.append([int(row[0]), float(row[1]), float(row[2]), float(row[3]),
                        float(row[4]), float(row[5])])
    return sorted(out, key=lambda r: r[0])


def backfill_ohlcv(api: Onchain, address: str, timeframe: str, created_epoch: int | None,
                   max_pages: int, limit: int = 1000) -> tuple[list[list[float]], dict]:
    """Page backwards with before_timestamp until we reach pool creation or the cap."""
    collected: list[list[float]] = []
    meta = {"pages": 0, "reached_creation": False, "api_min_ts": None,
            "calls_exhausted": False, "request_failed": False, "empty_response": False}
    before = None
    for _ in range(max_pages):
        body = api.ohlcv(address, timeframe, limit=limit, before_timestamp=before)
        meta["pages"] += 1
        if body is None:  # HTTP error / budget exhausted -- NOT the same as "no data"
            meta["request_failed"] = True
            break
        candles = candles_from(body)
        if not candles:
            meta["empty_response"] = True
            break
        collected.extend(candles)
        oldest = candles[0][0]
        if meta["api_min_ts"] is None or oldest < meta["api_min_ts"]:
            meta["api_min_ts"] = oldest
        if created_epoch is None:
            meta["stop_reason"] = "no_created_at"
            break
        if oldest <= created_epoch + step_seconds(timeframe):
            meta["reached_creation"] = True
            meta["stop_reason"] = "creation_reached"
            break
        if len(candles) < limit:
            # A short page means the API has no more candles -- an API-side floor,
            # NOT proof that we reached the pool's first trade.
            meta["stop_reason"] = "short_page"
            break
        before = oldest - 1
    else:
        meta["calls_exhausted"] = True
        meta["stop_reason"] = "page_cap"

    dedup = {c[0]: c for c in collected}
    return [dedup[k] for k in sorted(dedup)], meta


def step_seconds(timeframe: str) -> int:
    return {"day": 86400, "hour": 3600, "minute": 60, "second": 1}.get(timeframe, 3600)


def collect_pool(api: Onchain, pool: dict, args, out_dir: Path) -> dict:
    address = pool["address"]
    created = parse_iso(pool.get("pool_created_at"))
    created_epoch = int(created.timestamp()) if created else None
    result: dict = {"address": address, "pool": pool}

    detail = api.pool(address)
    result["detail"] = detail

    deep = (args.deep_hourly_pages
            if args.deep_hourly_pages and (pool.get("age_days") or 0) > 30
            else args.max_hourly_pages)
    daily, daily_meta = backfill_ohlcv(api, address, "day", created_epoch, args.max_daily_pages)
    hourly, hourly_meta = backfill_ohlcv(api, address, "hour", created_epoch, deep)
    hourly_meta["page_cap"] = deep

    result["daily"] = daily
    result["daily_meta"] = daily_meta
    result["hourly"] = hourly
    result["hourly_meta"] = hourly_meta

    trades_body = api.trades(address, trading_period="7d" if args.backend == "coingecko" else None)
    trades = (trades_body or {}).get("data") or []
    result["trades"] = [t.get("attributes", {}) for t in trades]
    result["trades_meta"] = {
        "count": len(result["trades"]),
        "next_cursor": ((trades_body or {}).get("meta") or {}).get("next_cursor"),
        "requested_period": "7d" if args.backend == "coingecko" else "default(last 300 / 24h)",
    }

    range_trades: list[dict] = []
    range_meta = {"attempted": False}
    if args.analyst:
        range_meta["attempted"] = True
        if created:
            # Documented as ISO date/datetime or UNIX timestamp; the API rejects a
            # trailing "Z", so UNIX seconds is the portable form.
            frm_epoch = int(created.timestamp())
            to_epoch = int(min(now_utc(), created + timedelta(days=30)).timestamp())
            frm, to = str(frm_epoch), str(to_epoch)
            pages = 0
            cursor = None
            while pages < args.max_trade_pages:
                body = api.trades_range(address, frm, to, per_page=300, cursor=cursor)
                pages += 1
                if not body:
                    break
                range_trades.extend([t.get("attributes", {}) for t in body.get("data", []) or []])
                cursor = (body.get("meta") or {}).get("next_cursor")
                if not cursor:
                    break
            range_meta.update({"pages": pages, "count": len(range_trades),
                               "complete": cursor is None,
                               "from": frm, "to": to,
                               "from_iso": iso_z(created),
                               "to_iso": iso_z(min(now_utc(), created + timedelta(days=30)))})
        else:
            range_meta["skipped"] = "no pool_created_at"
    result["range_trades"] = range_trades
    result["range_meta"] = range_meta

    liq: list[dict] = []
    liq_meta = {"attempted": False}
    if args.analyst:
        liq_meta["attempted"] = True
        cursor, pages = None, 0
        while pages < args.max_trade_pages:
            body = api.liquidity_events(address, per_page=50, cursor=cursor)
            pages += 1
            if not body:
                break
            liq.extend([e.get("attributes", {}) for e in body.get("data", []) or []])
            cursor = (body.get("meta") or {}).get("next_cursor")
            if not cursor:
                break
        liq_meta.update({"pages": pages, "count": len(liq), "complete": cursor is None})
    result["liquidity_events"] = liq
    result["liquidity_meta"] = liq_meta

    # token -> pools map for multi-pool / dedupe analysis (cost-capped)
    base_token = pool.get("base_token_address")
    if base_token and pool.get("sample_index", 0) < args.token_pools_limit:
        tp = api.token_pools(base_token, page=1)
        result["token_pools"] = [flatten_pool(i) for i in (tp or {}).get("data", []) or []]
    else:
        result["token_pools"] = []

    return result


# --------------------------------------------------------------------------- #
# metric feasibility (only what the data can actually support)
# --------------------------------------------------------------------------- #
def price_at(candles: list[list[float]], target_epoch: float, close: bool = True) -> float | None:
    """Price from the candle covering target_epoch (None if no covering candle)."""
    if not candles:
        return None
    step = candles[1][0] - candles[0][0] if len(candles) > 1 else 3600
    for c in candles:
        if c[0] <= target_epoch < c[0] + step:
            return c[4] if close else c[1]
    return None


def first_candle(candles: list[list[float]], at_or_after: float) -> list[float] | None:
    for c in candles:
        if c[0] >= at_or_after:
            return c
    return None


def metric_rows(pool: dict, hourly: list[list[float]], daily: list[list[float]],
                range_trades: list[dict], liq_events: list[dict], ref: datetime,
                analyst: bool, fetch_notes: dict | None = None) -> list[dict]:
    address = pool["address"]
    created = parse_iso(pool.get("pool_created_at"))
    rows: list[dict] = []
    fetch_notes = fetch_notes or {}

    def why(default: str) -> str:
        if fetch_notes.get("hourly_request_failed"):
            return default + " [hourly OHLCV request failed - see requests.jsonl]"
        return default

    def add(metric: str, status: str, value: Any = None, note: str = "") -> None:
        rows.append({"pool_address": address, "pool_name": pool.get("name", ""),
                     "age_days": pool.get("age_days"), "metric": metric,
                     "status": status, "value": value, "note": note})

    if created is None:
        for m in ("price_change_1h", "price_change_6h", "price_change_24h", "price_change_7d",
                  "volume_retention", "activity_retention", "liquidity_retention",
                  "buy_sell_ratio", "pool_inactivity"):
            add(m, "NOT_COMPUTABLE", None, "pool_created_at missing from pool metadata")
        return rows

    t0 = int(created.timestamp())
    age_h = (ref - created).total_seconds() / 3600.0
    entry = first_candle(hourly, t0)
    entry_price = entry[1] if entry else None
    entry_ts = entry[0] if entry else None

    if entry_price is None:
        add("price_change_1h", "NOT_COMPUTABLE", None, why("no hourly candle at/after pool_created_at"))
        add("price_change_6h", "NOT_COMPUTABLE", None, why("no hourly candle at/after pool_created_at"))
        add("price_change_24h", "NOT_COMPUTABLE", None, why("no hourly candle at/after pool_created_at"))
    else:
        for label, hours in (("price_change_1h", 1), ("price_change_6h", 6), ("price_change_24h", 24)):
            if age_h < hours:
                add(label, "NOT_YET_ELAPSED", None,
                    f"pool age {age_h:.1f}h < {hours}h at collection time")
                continue
            px = price_at(hourly, t0 + hours * 3600)
            if px is None:
                add(label, "GAP", None,
                    f"no hourly candle covering t0+{hours}h (gap or out of range)")
            else:
                add(label, "COMPUTED", round((px / entry_price - 1) * 100, 4),
                    f"entry={entry_price:.10g} at {iso_z(datetime.fromtimestamp(entry_ts, timezone.utc))}, "
                    f"t0+{hours}h={px:.10g}")

    # 7d from daily candles
    if age_h < 24 * 7:
        add("price_change_7d", "NOT_YET_ELAPSED", None, f"pool age {age_h / 24:.1f}d < 7d")
    else:
        px7 = price_at(daily, t0 + 7 * 86400)
        if px7 is None or entry_price is None:
            add("price_change_7d", "GAP", None, "no daily candle covering t0+7d")
        else:
            add("price_change_7d", "COMPUTED", round((px7 / entry_price - 1) * 100, 4),
                f"entry={entry_price:.10g}, t0+7d={px7:.10g}")

    # volume retention: day1 -> day7 on daily candles
    vols = {int(c[0] // 86400): c[5] for c in daily}
    d0 = int(t0 // 86400)
    v1, v7 = vols.get(d0 + 1), vols.get(d0 + 7)
    if len(daily) < 3:
        add("volume_retention", "NOT_COMPUTABLE", None, f"only {len(daily)} daily candles")
    elif age_h < 24 * 8:
        add("volume_retention", "NOT_YET_ELAPSED", None, "pool younger than 8 days")
    elif v1 is None or v7 is None:
        add("volume_retention", "GAP", None, "missing day+1 or day+7 candle")
    elif v1 <= 0:
        add("volume_retention", "NOT_COMPUTABLE", None, "day+1 volume is zero (ratio undefined)")
    else:
        add("volume_retention", "COMPUTED", round(v7 / v1, 4),
            f"vol day+1=${v1:.2f}, day+7=${v7:.2f} (day0 partial: ${vols.get(d0, 0):.2f})")

    # activity retention: needs trades across time; pool detail only has rolling windows
    if range_trades:
        days: dict[int, int] = {}
        for t in range_trades:
            ts = parse_iso(t.get("block_timestamp"))
            if ts:
                days[int(ts.timestamp() // 86400)] = days.get(int(ts.timestamp() // 86400), 0) + 1
        a1, a7 = days.get(d0 + 1, 0), days.get(d0 + 7, 0)
        slice_covers_day7 = bool(days) and max(days) >= d0 + 7
        if age_h >= 24 * 8 and a1 > 0 and slice_covers_day7:
            add("activity_retention", "COMPUTED", round(a7 / a1, 4),
                f"trades day+1={a1}, day+7={a7} from trades/range (Analyst)")
        else:
            add("activity_retention", "GAP", None,
                f"trade slice covers only {len(days)} day(s); day+1/day+7 outside the "
                "page-capped slice (endpoint returns newest first)")
    else:
        add("activity_retention", "NOT_COMPUTABLE_ON_PLAN", None,
            "only rolling-window counts (m5..h24) or 24h trade tail available; "
            "historical activity needs trades/range (Analyst+)")

    # liquidity retention: OHLCV has no reserve history
    if liq_events:
        adds = sum(fnum(e.get("volume_in_usd")) or 0 for e in liq_events if e.get("kind") == "add")
        rems = sum(fnum(e.get("volume_in_usd")) or 0 for e in liq_events if e.get("kind") == "remove")
        add("liquidity_retention", "PARTIAL", round(adds - rems, 2),
            f"net liquidity events (${adds:.0f} added, ${rems:.0f} removed) from {len(liq_events)} events; "
            "no absolute reserve at t0, so a ratio is not computable")
    else:
        add("liquidity_retention", "NOT_COMPUTABLE_ON_PLAN", None,
            "no reserve/liq history in OHLCV; liquidity_events is Analyst+ and documented from May 2026")

    # buy/sell -- trades/range returns NEWEST FIRST, so a page-capped slice covers
    # the tail of the window, not launch. Say exactly which slice was measured.
    if range_trades:
        stamps = sorted(s for s in (parse_iso(t.get("block_timestamp")) for t in range_trades) if s)
        buys = sum(1 for t in range_trades if t.get("kind") == "buy")
        sells = sum(1 for t in range_trades if t.get("kind") == "sell")
        slice_start, slice_end = (stamps[0], stamps[-1]) if stamps else (None, None)
        covers_launch = bool(slice_start and (slice_start - created).total_seconds() <= 3600)
        status = "COMPUTED_LAUNCH_WINDOW" if covers_launch else "COMPUTED_TAIL_SLICE"
        add("buy_sell_ratio", status, round(buys / sells, 4) if sells else None,
            f"buys={buys}, sells={sells} over trades returned in slice "
            f"{iso_z(slice_start) if slice_start else '?'} .. {iso_z(slice_end) if slice_end else '?'}"
            + ("" if covers_launch else"; slice does NOT start at launch - full pagination needed"))
    elif pool.get("tx_h24") is not None:
        add("buy_sell_ratio", "ROLLING_ONLY", None,
            "pool object exposes buys/sells for m5..h24 relative to NOW, not relative to launch")
    else:
        add("buy_sell_ratio", "NOT_COMPUTABLE", None, "no transaction breakdown returned")

    # pool inactivity from hourly gaps
    if len(hourly) >= 2:
        span = hourly[-1][0] - hourly[0][0]
        expected = span // 3600 + 1
        missing = max(0, expected - len(hourly))
        add("pool_inactivity", "COMPUTED", round(missing / expected, 4) if expected else None,
            f"{missing}/{expected} empty hourly intervals (share of flat hours) over "
            f"{span / 3600:.0f}h observed")
    else:
        add("pool_inactivity", "NOT_COMPUTABLE", None, "fewer than 2 hourly candles")

    return rows


def coverage_row(res: dict, ref: datetime) -> dict:
    pool = res["pool"]
    created = parse_iso(pool.get("pool_created_at"))
    hourly, daily = res["hourly"], res["daily"]
    detail = (res.get("detail") or {}).get("data", {}).get("attributes", {}) or {}

    def ts_of(candles):
        return candles[0][0] if candles else None

    first_h = ts_of(hourly)
    first_d = ts_of(daily)
    gap_h = (first_h - int(created.timestamp())) / 3600.0 if (created and first_h) else None
    gap_d = (first_d - int(created.timestamp())) / 86400.0 if (created and first_d) else None

    # hourly gaps
    gaps = 0
    max_gap_h = 0.0
    for a, b in zip(hourly, hourly[1:]):
        step = (b[0] - a[0]) / 3600.0
        if step > 1.5:
            gaps += 1
            max_gap_h = max(max_gap_h, step)

    trades = res["trades"]
    t_first = min((parse_iso(t.get("block_timestamp")) for t in trades
                   if parse_iso(t.get("block_timestamp"))), default=None)
    t_last = max((parse_iso(t.get("block_timestamp")) for t in trades
                  if parse_iso(t.get("block_timestamp"))), default=None)

    return {
        "pool_address": pool["address"],
        "pool_name": pool.get("name"),
        "dex": pool.get("dex"),
        "base_token_address": pool.get("base_token_address"),
        "quote_token_address": pool.get("quote_token_address"),
        "pool_created_at": pool.get("pool_created_at"),
        "age_days": pool.get("age_days"),
        "age_bucket": pool.get("age_bucket"),
        "pool_created_at_present": bool(pool.get("pool_created_at")),
        "detail_pool_created_at": detail.get("pool_created_at"),
        "reserve_in_usd": detail.get("reserve_in_usd") or pool.get("reserve_in_usd"),
        "volume_h24": (detail.get("volume_usd") or {}).get("h24") or pool.get("volume_h24"),
        "daily_candles": len(daily),
        "daily_pages": res["daily_meta"]["pages"],
        "daily_reached_creation": res["daily_meta"]["reached_creation"],
        "daily_stop_reason": res["daily_meta"].get("stop_reason"),
        "daily_request_failed": res["daily_meta"].get("request_failed", False),
        "daily_empty_response": res["daily_meta"].get("empty_response", False),
        "daily_earliest": iso_z(datetime.fromtimestamp(first_d, timezone.utc)) if first_d else None,
        "daily_earliest_gap_after_creation_days": round(gap_d, 3) if gap_d is not None else None,
        "hourly_candles": len(hourly),
        "hourly_pages": res["hourly_meta"]["pages"],
        "hourly_page_cap": res["hourly_meta"].get("page_cap"),
        "hourly_reached_creation": res["hourly_meta"]["reached_creation"],
        "hourly_stop_reason": res["hourly_meta"].get("stop_reason"),
        "hourly_request_failed": res["hourly_meta"].get("request_failed", False),
        "hourly_empty_response": res["hourly_meta"].get("empty_response", False),
        "hourly_earliest": iso_z(datetime.fromtimestamp(first_h, timezone.utc)) if first_h else None,
        "hourly_earliest_gap_after_creation_hours": round(gap_h, 3) if gap_h is not None else None,
        "hourly_internal_gap_count": gaps,
        "hourly_max_gap_hours": round(max_gap_h, 2),
        "trades_returned": len(trades),
        "trades_earliest": iso_z(t_first) if t_first else None,
        "trades_latest": iso_z(t_last) if t_last else None,
        "trades_cursor_truncated": bool(res["trades_meta"].get("next_cursor")),
        "range_trades_returned": len(res.get("range_trades") or []),
        "range_trades_complete": res.get("range_meta", {}).get("complete"),
        "range_trades_pages": res.get("range_meta", {}).get("pages"),
        "range_trades_earliest": min((t.get("block_timestamp") for t in res.get("range_trades") or []),
                                     default=None),
        "range_trades_latest": max((t.get("block_timestamp") for t in res.get("range_trades") or []),
                                   default=None),
        "liquidity_events": len(res.get("liquidity_events") or []),
        "liquidity_events_attempted": res.get("liquidity_meta", {}).get("attempted"),
        "pools_for_same_base_token": len(res.get("token_pools") or []),
    }


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rigzy Phase 0 CoinGecko onchain feasibility spike")
    ap.add_argument("--backend", choices=["coingecko", "public"], default="coingecko")
    ap.add_argument("--tier", choices=["pro", "demo"], default="pro")
    ap.add_argument("--pools", type=int, default=12)
    ap.add_argument("--out", default="data/feasibility")
    ap.add_argument("--pages-new", type=int, default=3)
    ap.add_argument("--pages-top", type=int, default=4)
    ap.add_argument("--max-daily-pages", type=int, default=2,
                    help="OHLCV day backfill pages (1000 candles per page)")
    ap.add_argument("--max-hourly-pages", type=int, default=2,
                    help="OHLCV hour backfill pages (1000 candles per page)")
    ap.add_argument("--deep-hourly-pages", type=int, default=0,
                    help="for pools older than 30d, page this many hours back to test "
                         "whether history reaches pool creation (0 = off)")
    ap.add_argument("--max-trade-pages", type=int, default=2)
    ap.add_argument("--token-pools-limit", type=int, default=4,
                    help="how many sampled pools get a token->pools expansion call")
    ap.add_argument("--max-requests", type=int, default=0, help="0 = unlimited")
    ap.add_argument("--min-interval", type=float, default=None,
                    help="seconds between calls; defaults to the documented plan limit")
    ap.add_argument("--analyst", action="store_true",
                    help="also call Analyst+ endpoints (trades/range, liquidity_events)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    interval_default = PLAN_LIMITS[args.backend if args.backend == "public" else args.tier][0]
    api = ApiClient(
        backend=args.backend,
        tier=args.tier,
        min_interval=args.min_interval if args.min_interval is not None else interval_default,
        max_requests=args.max_requests,
        out_dir=out_dir,
    )
    if args.backend == "coingecko" and not api.key_present:
        print("FATAL: COINGECKO_API_KEY is not set. Export it, or use --backend public "
              "(keyless mirror of the same data) to validate schema and coverage.", file=sys.stderr)
        return 2

    onchain = Onchain(api)
    started = now_utc()
    print(f"backend={args.backend} tier={args.tier} network={NETWORK} "
          f"key_present={api.key_present} min_interval={api.min_interval}s")

    nets = onchain.networks()
    solana_ok = bool(nets and any(n.get("id") == NETWORK for n in nets.get("data", []) or []))
    print(f"networks call: {'solana present' if solana_ok else 'solana NOT found in page 1'}")

    pools, disc_meta = discover(onchain, args.pages_new, args.pages_top, True, max_calls=12)
    ref = now_utc()
    selected = select_pools(pools, ref, args.pools, seed=args.seed)
    print(f"discovered {disc_meta['pools_seen']} pools, selected {len(selected)}")

    results = []
    for i, pool in enumerate(selected, 1):
        print(f"[{i}/{len(selected)}] {pool['address']} age={pool['age_days']}d "
              f"bucket={pool['age_bucket']} vol24={pool.get('volume_h24')}")
        results.append(collect_pool(onchain, pool, args, out_dir))

    # ---------------- sanitized raw samples ---------------- #
    def dump(name: str, payload: Any, trim: int = 3) -> None:
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            payload = {**payload, "data": payload["data"][:trim]}
        (raw_dir / f"{name}.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False)[:60_000], encoding="utf-8")

    if results:
        dump("sample_new_pools", onchain.new_pools(1))
        dump("sample_pool_detail", results[0].get("detail"))
        dump("sample_ohlcv_hour", onchain.ohlcv(selected[0]["address"], "hour", limit=10))
        dump("sample_trades", onchain.trades(selected[0]["address"]))

    # ---------------- tabular outputs ---------------- #
    pool_rows = []
    for res in results:
        p = res["pool"]
        detail = (res.get("detail") or {}).get("data", {}).get("attributes", {}) or {}
        pool_rows.append({
            **{k: p.get(k) for k in ("address", "name", "dex", "base_token_address",
                                     "quote_token_address", "pool_created_at", "age_days",
                                     "age_bucket", "discovery_sources")},
            "reserve_in_usd": detail.get("reserve_in_usd") or p.get("reserve_in_usd"),
            "volume_h24": (detail.get("volume_usd") or {}).get("h24") or p.get("volume_h24"),
            "fdv_usd": detail.get("fdv_usd") or p.get("fdv_usd"),
            "detail_pool_created_at": detail.get("pool_created_at"),
            "launchpad_json": json.dumps(detail.get("launchpad_details"), ensure_ascii=False)
                               if detail.get("launchpad_details") else "",
        })
    write_csv(out_dir / "pool_sample.csv", pool_rows)

    cov_rows = [coverage_row(res, ref) for res in results]
    write_csv(out_dir / "coverage.csv", cov_rows)

    daily_rows = []
    for res in results:
        for c in res["daily"]:
            daily_rows.append({"pool_address": res["pool"]["address"],
                               "timestamp": c[0],
                               "ts_iso": iso_z(datetime.fromtimestamp(c[0], timezone.utc)),
                               "open": c[1], "high": c[2], "low": c[3],
                               "close": c[4], "volume_usd": c[5]})
    write_csv(out_dir / "ohlcv_daily.csv", daily_rows)

    hourly_rows = []
    for res in results:
        for c in res["hourly"]:
            hourly_rows.append({"pool_address": res["pool"]["address"],
                                "timestamp": c[0],
                                "ts_iso": iso_z(datetime.fromtimestamp(c[0], timezone.utc)),
                                "open": c[1], "high": c[2], "low": c[3],
                                "close": c[4], "volume_usd": c[5]})
    write_csv(out_dir / "ohlcv_hourly.csv", hourly_rows)

    trade_rows = []
    for res in results:
        for t in res["trades"][:50]:
            trade_rows.append({"pool_address": res["pool"]["address"],
                               "block_timestamp": t.get("block_timestamp"),
                               "kind": t.get("kind"),
                               "volume_in_usd": t.get("volume_in_usd"),
                               "price_to_in_usd": t.get("price_to_in_usd"),
                               "tx_from_address": t.get("tx_from_address"),
                               "tx_hash": (t.get("tx_hash") or "")[:16] + "..."})
    write_csv(out_dir / "trades_sample.csv", trade_rows)

    token_map = []
    for res in results:
        base = res["pool"].get("base_token_address")
        seen = set()
        for tp in res.get("token_pools") or []:
            key = tp["address"]
            if key in seen:
                continue
            seen.add(key)
            token_map.append({"base_token_address": base,
                              "pool_address": tp["address"],
                              "pool_created_at": tp.get("pool_created_at"),
                              "dex": tp.get("dex"),
                              "reserve_in_usd": tp.get("reserve_in_usd"),
                              "volume_h24": tp.get("volume_h24"),
                              "is_sampled_pool": tp["address"] == res["pool"]["address"]})
    write_csv(out_dir / "token_pool_map.csv", token_map)

    mrows: list[dict] = []
    for res in results:
        mrows.extend(metric_rows(res["pool"], res["hourly"], res["daily"],
                                 res.get("range_trades") or [], res.get("liquidity_events") or [],
                                 ref, args.analyst,
                                 {"hourly_request_failed": res["hourly_meta"].get("request_failed"),
                                  "daily_request_failed": res["daily_meta"].get("request_failed")}))
    write_csv(out_dir / "metrics_feasibility.csv", mrows)

    # ---------------- request ledger ---------------- #
    with (out_dir / "requests.jsonl").open("w", encoding="utf-8") as fh:
        for entry in api.ledger:
            fh.write(json.dumps({**entry, "path": _sanitize_url(f"{api.base_url}{entry['path']}")},
                                ensure_ascii=False) + "\n")

    status_counts: dict[str, int] = {}
    for e in api.ledger:
        key = str(e.get("status"))
        status_counts[key] = status_counts.get(key, 0) + 1

    metric_summary: dict[str, dict[str, int]] = {}
    for row in mrows:
        metric_summary.setdefault(row["metric"], {})
        metric_summary[row["metric"]][row["status"]] = \
            metric_summary[row["metric"]].get(row["status"], 0) + 1

    manifest = {
        "generated_at": iso_z(now_utc()),
        "duration_seconds": round((now_utc() - started).total_seconds(), 1),
        "backend": args.backend,
        "tier": args.tier,
        "base_url": api.base_url,
        "api_key_present": api.key_present,
        "network": NETWORK,
        "solana_in_networks_list": solana_ok,
        "args": vars(args),
        "requests_made": api.requests_made,
        "status_counts": status_counts,
        "error_count": len(api.errors),
        "errors": api.errors[:20],
        "discovery": disc_meta,
        "pools_discovered": len(pools),
        "pools_sampled": len(selected),
        "age_bucket_counts": {b: sum(1 for p in selected if p["age_bucket"] == b)
                              for b, _, _ in AGE_BUCKETS},
        "metric_status_summary": metric_summary,
        "files": sorted(p.name for p in out_dir.glob("*") if p.is_file()),
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(json.dumps({"requests_made": api.requests_made, "status_counts": status_counts,
                      "pools_sampled": len(selected),
                      "age_buckets": manifest["age_bucket_counts"],
                      "metric_summary": metric_summary}, indent=2))
    print(f"wrote {out_dir.resolve()}")
    return 0 if not api.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
