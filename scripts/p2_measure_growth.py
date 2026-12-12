"""Measure P2 storage growth on a copy of a real database (offline).

Copies the source database, applies migration 0004, then replays every cached list-feed body in
``http_cache`` through ``record_observations``. No network call is made: the bodies are the ones
the pipeline already paid for. Reports page-count size before and after, row counts and the
measured bytes per observation row.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.db.connect import connect  # noqa: E402
from backend.db.migrations import migrate, schema_version  # noqa: E402
from backend.jobs.flow import prune_observations, record_observations  # noqa: E402

SOURCE = Path("var/soak/m8_soak.db")
COPY = Path("var/soak/p2_measure.db")
FEEDS = ("new_pools", "megafilter", "trending_pools", "token_pools")


def size_bytes(conn: sqlite3.Connection) -> int:
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    page = conn.execute("PRAGMA page_size").fetchone()[0]
    return int(pages) * int(page)


def main() -> int:
    COPY.unlink(missing_ok=True)
    for suffix in ("-wal", "-shm"):
        Path(str(COPY) + suffix).unlink(missing_ok=True)
    shutil.copyfile(SOURCE, COPY)

    conn = connect(COPY)
    try:
        before_version = schema_version(conn)
        migrate(conn)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = size_bytes(conn)

        rows = conn.execute(
            "SELECT endpoint, body, fetched_at FROM http_cache"
            " WHERE endpoint IN ('new_pools','megafilter','trending_pools','token_pools')"
            " ORDER BY fetched_at"
        ).fetchall()

        counters = {
            "flow_inserted": 0,
            "reserve_inserted": 0,
            "flow_skipped_no_pool": 0,
            "flow_failed": 0,
        }
        bodies = 0
        items = 0
        for row in rows:
            try:
                body = json.loads(row["body"])
            except (TypeError, ValueError):
                continue
            data = body.get("data")
            if not isinstance(data, list):
                continue
            bodies += 1
            items += len(data)
            record_observations(
                conn,
                data,
                source=row["endpoint"],
                observed_ts=int(row["fetched_at"]),
                retrieved_at=int(row["fetched_at"]),
                counters=counters,
            )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        after = size_bytes(conn)

        flow_rows = conn.execute("SELECT count(*) FROM pool_flow_snapshot").fetchone()[0]
        reserve_rows = conn.execute("SELECT count(*) FROM pool_reserve").fetchone()[0]
        pools_with_flow = conn.execute(
            "SELECT count(DISTINCT pool_address) FROM pool_flow_snapshot"
        ).fetchone()[0]
        observations = conn.execute(
            "SELECT count(DISTINCT observed_ts) FROM pool_flow_snapshot"
        ).fetchone()[0]
        removed = prune_observations(conn, now=conn.execute(
            "SELECT max(fetched_at) FROM http_cache"
        ).fetchone()[0])
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        pruned = size_bytes(conn)

        total_rows = flow_rows + reserve_rows
        report = {
            "source": str(SOURCE),
            "copy": str(COPY),
            "schema_version_before": before_version,
            "schema_version_after": schema_version(conn),
            "cached_bodies_replayed": bodies,
            "feed_items_seen": items,
            "flow_rows": flow_rows,
            "reserve_rows": reserve_rows,
            "pools_with_flow": pools_with_flow,
            "distinct_observations": observations,
            "counters": counters,
            "size_before_bytes": before,
            "size_after_bytes": after,
            "growth_bytes": after - before,
            "measured_bytes_per_row": round((after - before) / total_rows, 1) if total_rows else 0,
            "retention_pruned": removed,
            "size_after_prune_bytes": pruned,
        }
    finally:
        conn.close()

    print(json.dumps(report, indent=2))
    Path("var/p2_growth_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
