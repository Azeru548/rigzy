#!/usr/bin/env python3
"""Rigzy -- M1 live smoke test (3 calls, no M2 work).

Proves the production client against the real Analyst API with the smallest possible
spend: one list feed, one pool detail, one token OHLCV series. Every call goes through the
normal client path, so the shared limiter, the application budget guard, the ledger and the
cache rules all apply. Nothing here bypasses or raises the budget caps.

Checks performed
  1. ``networks/solana/new_pools``        -- response parsed by ``CoinGeckoOnchain.new_pools``
  2. ``networks/solana/pools/{address}``  -- parsed by ``pool_detail`` (known Phase 0/1 pool)
  3. ``networks/solana/tokens/{mint}/ohlcv/hour`` -- parsed by ``token_ohlcv``
  4. one ``api_request`` ledger row per attempt, ``cache_hit=0``, ``credits_assumed=1``
  5. the API key is absent from the console report, the ledger, the cache and the database file

Usage:
  set -a; . ./.env; set +a
  python scripts/live_smoke.py

Exit status is 0 only when every check passes; a failure prints the exact error and exits 1.
Every run starts from a dedicated smoke database (``var/live_m1_smoke.db``) so the ledger
counts below are unambiguous. ``var/`` is git-ignored.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # allow ``python scripts/live_smoke.py``
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.sources.client import ClientConfig, CoinGeckoClient  # noqa: E402
from backend.sources.coingecko import CoinGeckoOnchain  # noqa: E402
from backend.sources.errors import SourceError  # noqa: E402

#: Taken from the Phase 1 evidence (``data/phase1``): the launch pool and base mint of the
#: same pumpswap token used throughout the Phase 2 worked example.
POOL = "6QBZTrQjWFe5o57yVivdHbjizXoWRV4pw5nZ9iCSgBby"
MINT = "4nudep46jxo3zfFX17dtVGDSrw2PGGHuVioxXLbypump"

SMOKE_DB = Path("var/live_m1_smoke.db")
REPORT_PATH = Path("var/live_m1_smoke_report.json")


def mask(path: str) -> str:
    return path


def scan_rows(conn, secret: str) -> list[str]:
    """Return the names of any ledger/cache column that contains the key."""
    leaks: list[str] = []
    checks = {
        "api_request": ("endpoint", "path", "error"),
        "http_cache": ("cache_key", "endpoint", "path", "params", "body"),
    }
    for table, columns in checks.items():
        for column in columns:
            hits = conn.execute(
                f"SELECT count(*) FROM {table} WHERE {column} LIKE ?", (f"%{secret}%",)
            ).fetchone()[0]
            if hits:
                leaks.append(f"{table}.{column}")
    return leaks


def scan_file(path: Path, secret: str) -> list[str]:
    leaks: list[str] = []
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        if candidate.exists() and secret.encode("utf-8") in candidate.read_bytes():
            leaks.append(candidate.name)
    return leaks


def main() -> int:
    config = ClientConfig.from_env()

    SMOKE_DB.parent.mkdir(parents=True, exist_ok=True)
    SMOKE_DB.unlink(missing_ok=True)
    for suffix in ("-wal", "-shm"):
        Path(str(SMOKE_DB) + suffix).unlink(missing_ok=True)

    from backend.db.migrate import init_db

    conn = init_db(SMOKE_DB)
    report: dict = {
        "started_at": int(time.time()),
        "database": str(SMOKE_DB),
        "key_loaded": True,  # value is never printed, stored or reported
        "budget": {"hour_cap": config.hour_cap, "day_cap": config.day_cap},
        "calls": [],
        "ledger": [],
        "checks": {},
        "ok": False,
    }
    failures: list[str] = []

    try:
        with CoinGeckoClient(config, conn) as client:
            onchain = CoinGeckoOnchain(client)

            def attempt(name: str, call) -> object | None:
                started = time.time()
                try:
                    result = call()
                except SourceError as exc:
                    report["calls"].append(
                        {
                            "call": name,
                            "ok": False,
                            "elapsed_s": round(time.time() - started, 3),
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
                    failures.append(f"{name}: {type(exc).__name__}: {exc}")
                    return None
                report["calls"].append(
                    {"call": name, "ok": True, "elapsed_s": round(time.time() - started, 3)}
                )
                return result

            # 1. list feed ------------------------------------------------------
            page = attempt("new_pools", lambda: onchain.new_pools(page=1))
            if page is not None:
                addresses = [item["attributes"].get("address") for item in page.items]
                report["new_pools"] = {
                    "path": page.response.path if page.response else None,
                    "http_status": page.response.status if page.response else None,
                    "items": len(page.items),
                    "meta": page.meta,
                    "first_address": addresses[0] if addresses else None,
                    "all_items_parsed": all(a for a in addresses),
                }
                if not page.items:
                    failures.append("new_pools: empty page")
                if not all(a for a in addresses):
                    failures.append("new_pools: an item has no attributes.address")

            # 2. pool detail ----------------------------------------------------
            # The verified body (Phase 0, ``sample_pool_detail.json``) carries 18 attributes;
            # the included base/quote tokens are side-loaded under top-level ``included`` and
            # referenced from ``data.relationships``, so they are not attributes at all.
            detail = attempt("pool_detail", lambda: onchain.pool_detail(POOL))
            if detail is not None:
                volume = detail.get("volume_usd")
                transactions = detail.get("transactions")
                report["pool_detail"] = {
                    "address": detail.get("address"),
                    "name": detail.get("name"),
                    "pool_created_at": detail.get("pool_created_at"),
                    "reserve_in_usd": detail.get("reserve_in_usd"),
                    "volume_windows": sorted(volume) if isinstance(volume, dict) else None,
                    "transaction_windows": (
                        sorted(transactions) if isinstance(transactions, dict) else None
                    ),
                    "attribute_keys": sorted(detail.keys()),
                }
                if detail.get("address") != POOL:
                    failures.append(f"pool_detail: address {detail.get('address')!r} != {POOL}")
                if not detail.get("pool_created_at"):
                    failures.append("pool_detail: missing pool_created_at")
                if not isinstance(volume, dict) or "h24" not in volume:
                    failures.append("pool_detail: missing volume_usd rolling windows")

            # 3. token OHLCV ----------------------------------------------------
            series = attempt("token_ohlcv", lambda: onchain.token_ohlcv(MINT, "hour"))
            if series is not None:
                report["token_ohlcv"] = {
                    "path": series.response.path if series.response else None,
                    "http_status": series.response.status if series.response else None,
                    "candles": len(series.candles),
                    "newest_ts": series.newest_ts,
                    "oldest_ts": series.candles[0].ts if series.candles else None,
                    "last_close": series.candles[-1].close if series.candles else None,
                    "sorted": [c.ts for c in series.candles] == sorted(c.ts for c in series.candles),
                }
                # An empty series is a valid (documented) answer, not a failure of the client.
                if not report["token_ohlcv"]["sorted"]:
                    failures.append("token_ohlcv: candles are not sorted")

            # 4. ledger ---------------------------------------------------------
            rows = conn.execute(
                "SELECT id, endpoint, path, http_status, latency_ms, attempt, cache_hit,"
                " credits_assumed, requested_at, error FROM api_request ORDER BY id"
            ).fetchall()
            report["ledger"] = [dict(row) for row in rows]
            expected = 3
            if len(rows) != expected:
                failures.append(f"ledger: expected {expected} rows, found {len(rows)}")
            for row in rows:
                if row["cache_hit"] != 0:
                    failures.append(f"ledger row {row['id']}: unexpected cache hit")
                if row["credits_assumed"] != 1:
                    failures.append(f"ledger row {row['id']}: credits_assumed != 1")
                if row["http_status"] != 200:
                    failures.append(f"ledger row {row['id']}: HTTP {row['http_status']}")
                if row["attempt"] != 1:
                    failures.append(f"ledger row {row['id']}: attempt {row['attempt']} (retry spent)")
                if row["error"] is not None:
                    failures.append(f"ledger row {row['id']}: error {row['error']!r}")
            report["checks"]["credits_assumed_total"] = sum(
                row["credits_assumed"] for row in rows
            )

            # 5. secret absence ------------------------------------------------
            text = json.dumps(report, default=str)
            if config.api_key in text:
                failures.append("secret: the API key appears in the report")
            leaks = scan_rows(conn, config.api_key)
            if leaks:
                failures.append(f"secret: key found in {', '.join(leaks)}")
            report["checks"]["secret_leaks"] = leaks
    finally:
        conn.close()

    file_leaks = scan_file(SMOKE_DB, config.api_key)
    report["checks"]["secret_leaks_in_db_files"] = file_leaks
    if file_leaks:
        failures.append(f"secret: key found in {', '.join(file_leaks)}")

    report["checks"]["budget_used_hour"] = len(report["ledger"])
    report["ok"] = not failures
    report["failures"] = failures
    report["finished_at"] = int(time.time())

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    print(f"\nreport written to {REPORT_PATH}")
    if failures:
        print("\nLIVE SMOKE TEST FAILED", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print("\nLIVE SMOKE TEST PASSED: 3 authenticated calls, 3 ledger rows, no key leak")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
