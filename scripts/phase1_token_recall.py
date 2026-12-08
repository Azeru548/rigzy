#!/usr/bin/env python3
"""
Rigzy -- Phase 1 token->pools recall probe.

The aggregate Phase 1 sweep samples expansion across all eligible launches, which is
dominated by 0-day tokens that only have one pool. This probe measures multi-pool
recall on MATURE launches instead, where duplicate/expansion pools actually exist.

Questions:
  * How many pools does one mint actually have?
  * Does page 1 hit the 20-row cap (i.e. is the count a floor)?
  * Does `include_inactive_source=true` return pools that are otherwise hidden?
  * Is the earliest pool returned older than the pool discovery had (launch missed)?

Usage:
  set -a; . ./.env; set +a
  python scripts/phase1_token_recall.py --out data/phase1 --limit 10 --pages 4
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from coingecko_spike import ApiClient, iso_z, parse_iso, NETWORK


def load_mature(coverage_csv: Path, limit: int, min_age: float) -> list[dict]:
    rows = list(csv.DictReader(coverage_csv.open(encoding="utf-8")))
    rows = [r for r in rows if r.get("age_days") and float(r["age_days"]) >= min_age]
    rows.sort(key=lambda r: float(r["age_days"]))
    return rows[:limit]


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Rigzy Phase 1 token->pools recall probe")
    ap.add_argument("--out", default="data/phase1")
    ap.add_argument("--coverage-csv", default="data/phase1/coverage.csv")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--min-age", type=float, default=1.0)
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--min-interval", type=float, default=0.28)
    args = ap.parse_args(argv)

    if not os.environ.get("COINGECKO_API_KEY", "").strip():
        print("FATAL: COINGECKO_API_KEY is not set.", file=sys.stderr)
        return 2

    out = Path(args.out)
    api = ApiClient(backend="coingecko", tier="pro", min_interval=args.min_interval,
                    max_requests=0, out_dir=out)

    def pools(mint: str, page: int, inactive: bool) -> dict | None:
        return api.get(f"/networks/{NETWORK}/tokens/{mint}/pools",
                       {"page": page, "include": "base_token,quote_token,dex",
                        "include_inactive_source": "true" if inactive else None},
                       label=f"tokpools:{mint}:p{page}{':inactive' if inactive else ''}")

    targets = load_mature(Path(args.coverage_csv), args.limit, args.min_age)
    print(f"mature targets: {len(targets)}")
    rows: list[dict] = []

    for r in targets:
        mint = r["launched_mint"]
        seen: dict[str, dict] = {}
        pages = 0
        last_page_full = False
        for page in range(1, args.pages + 1):
            body = pools(mint, page, False)
            pages += 1
            if body is None:
                break
            batch = body.get("data") or []
            for item in batch:
                a = item.get("attributes") or {}
                seen[a.get("address") or item.get("id")] = {
                    "address": a.get("address"),
                    "created_at": a.get("pool_created_at"),
                    "dex": (((item.get("relationships") or {}).get("dex") or {}).get("data") or {}).get("id"),
                    "reserve": a.get("reserve_in_usd"),
                }
            last_page_full = len(batch) >= 20
            if not last_page_full:
                break

        # does include_inactive_source surface anything extra?
        inactive_extra = 0
        body = pools(mint, 1, True)
        if body:
            for item in body.get("data") or []:
                addr = (item.get("attributes") or {}).get("address")
                if addr and addr not in seen:
                    inactive_extra += 1
                    a = item.get("attributes") or {}
                    seen[addr] = {"address": addr, "created_at": a.get("pool_created_at"),
                                  "dex": None, "reserve": a.get("reserve_in_usd")}

        created = [parse_iso(v["created_at"]) for v in seen.values() if parse_iso(v["created_at"])]
        earliest = min(created) if created else None
        ours = parse_iso(r["canonical_pool_created"]) if r.get("canonical_pool_created") else parse_iso(r["created_at"])
        # `truncated` is the only honest undercount signal: the last page we were
        # willing to fetch was still full, so the real count is >= what we saw.
        truncated = last_page_full and pages >= args.pages
        row = {
            "launched_mint": mint,
            "symbol": r.get("symbol", ""),
            "age_days": r.get("age_days"),
            "canonical_pool": r.get("canonical_pool"),
            "canonical_created_at": r.get("created_at"),
            "pools_found": len(seen),
            "count_is_floor": truncated,
            "pages_fetched": pages,
            "inactive_only_extra_pools": inactive_extra,
            "earliest_pool_created_at": iso_z(earliest) if earliest else None,
            "earliest_pool": min(seen.items(), key=lambda kv: kv[1]["created_at"] or "9999")[0] if seen else None,
            "discovery_missed_earlier_pool": bool(earliest and parse_iso(r.get("created_at")) and earliest < parse_iso(r["created_at"])),
            "dexes": ",".join(sorted({v["dex"] for v in seen.values() if v["dex"]})),
        }
        rows.append(row)
        print(f"  {row['symbol'][:14]:<14} pools={row['pools_found']:>3} pages={pages} floor={truncated} "
              f"inactive_extra={inactive_extra} earliest={row['earliest_pool_created_at']} "
              f"missed_earlier={row['discovery_missed_earlier_pool']}")

    out.mkdir(parents=True, exist_ok=True)
    with (out / "token_recall_mature.csv").open("w", newline="", encoding="utf-8") as fh:
        names = list(rows[0].keys()) if rows else []
        w = csv.DictWriter(fh, fieldnames=names)
        w.writeheader()
        w.writerows(rows)

    summary = {
        "generated_at": iso_z(datetime.now(timezone.utc)),
        "requests_made": api.requests_made,
        "status_counts": {str(s): sum(1 for e in api.ledger if e.get("status") == s)
                          for s in {e.get("status") for e in api.ledger}},
        "tokens_probed": len(rows),
        "pools_found_total": sum(r["pools_found"] for r in rows),
        "tokens_with_multiple_pools": sum(1 for r in rows if r["pools_found"] > 1),
        "tokens_with_count_as_floor": sum(1 for r in rows if r["count_is_floor"]),
        "max_pages_fetched": max((r["pages_fetched"] for r in rows), default=0),
        "tokens_with_inactive_extra": sum(1 for r in rows if r["inactive_only_extra_pools"] > 0),
        "tokens_where_discovery_missed_earliest": sum(1 for r in rows if r["discovery_missed_earlier_pool"]),
        "max_pools_one_token": max((r["pools_found"] for r in rows), default=0),
        "rows": rows,
    }
    (out / "token_recall_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
