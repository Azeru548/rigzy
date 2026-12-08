"""Execute every ```sql fence in the Phase 2 data model against a temp SQLite DB.

Two roles:

* ``python scripts/phase2_validate_schema.py`` — standalone check that the documented DDL is
  executable and that its invariants reject bad rows.
* imported (see ``backend/tests/test_schema.py``) — builds a reference database straight from
  the research document so the production schema can be compared against it object by object.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOC = PROJECT_ROOT / "research" / "PHASE_2_DATA_MODEL.md"

SQL_FENCE = re.compile(r"```sql\n(.*?)```", re.S)


def load_document_sql(path: str | Path = DEFAULT_DOC) -> list[str]:
    """Return the SQL of every fenced block in the data model, in document order."""
    return SQL_FENCE.findall(Path(path).read_text(encoding="utf-8"))


def strip_sql_comments(sql: str) -> str:
    """Remove ``--`` comments without touching quoted literals."""
    out: list[str] = []
    i = 0
    in_quote = False
    while i < len(sql):
        ch = sql[i]
        if in_quote:
            out.append(ch)
            if ch == "'":
                in_quote = False
            i += 1
            continue
        if ch == "'":
            in_quote = True
            out.append(ch)
            i += 1
            continue
        if ch == "-" and sql.startswith("--", i):
            newline = sql.find("\n", i)
            if newline == -1:
                break
            i = newline
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def normalize_sql(sql: str) -> str:
    """Canonical form for comparing two copies of the same schema object."""
    body = strip_sql_comments(sql).replace("\r\n", "\n")
    body = " ".join(body.split())
    return body.rstrip(";").strip().lower()


def build_reference_db(path: str | Path = DEFAULT_DOC) -> sqlite3.Connection:
    """Build an in-memory database from the research document's DDL."""
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys = ON")
    for block in load_document_sql(path):
        db.executescript(block)
    return db


def object_sql(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """Map ``(type, name)`` to normalized SQL for every user object in ``conn``."""
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL"
    ).fetchall()
    return {(row[0], row[1]): normalize_sql(row[2]) for row in rows}


def _check_constraints(db: sqlite3.Connection) -> None:
    now = 1_764_800_000
    db.execute("INSERT INTO ingest_run(run_id,job,started_at,outcome) VALUES('r1','observe',?,'ok')", (now,))
    launch_day = db.execute("SELECT strftime('%Y-%m-%d', ?, 'unixepoch')", (now,)).fetchone()[0]
    print(f"  fixture launch_day -> {launch_day}")
    db.execute("INSERT INTO token(mint,launch_ts,launch_day,state,created_at,updated_at) "
               "VALUES('MINT1',?,?,'OBSERVING',?,?)", (now, launch_day, now, now))
    db.execute("INSERT INTO pool(address,mint,dex,created_ts,first_seen_at,updated_at) "
               "VALUES('POOL1','MINT1','pumpswap',?,?,?)", (now, now, now))
    db.execute("UPDATE token SET canonical_pool='POOL1', identity_confidence='HIGH' WHERE mint='MINT1'")

    def expect_fail(sql, args=(), label=""):
        try:
            db.execute(sql, args)
        except sqlite3.IntegrityError as e:
            print(f"  ok: rejected {label} ({str(e)[:60]})")
            return
        print(f"  FAIL: accepted invalid row: {label}")
        raise SystemExit(1)

    expect_fail("INSERT INTO metric(mint,metric,horizon,status,value,computed_at) "
                "VALUES('MINT1','price_change','1h','UNAVAILABLE',0.0,?)", (now,),
                "value on UNAVAILABLE")
    expect_fail("INSERT INTO metric(mint,metric,horizon,status,computed_at) "
                "VALUES('MINT1','price_change','1h','COMPUTED',?)", (now,),
                "COMPUTED with null value")
    expect_fail("INSERT INTO metric(mint,metric,horizon,status,computed_at) "
                "VALUES('MINT1','volume_decay','1h','UNAVAILABLE',?)", (now,),
                "volume_decay with horizon")
    expect_fail("INSERT INTO token(mint,launch_ts,launch_day,created_at,updated_at) "
                "VALUES('MINT2',?,'2025-01-01',?,?)", (now, now, now),
                "launch_day not derived from launch_ts")

    db.execute("INSERT INTO metric(mint,metric,horizon,status,value,bucket_ts,computed_at) "
               "VALUES('MINT1','price_change','1h','COMPUTED',0.41,?,?)", (now, now))
    db.execute("INSERT INTO metric(mint,metric,horizon,status,value,bucket_ts,computed_at,series_scope) "
               "VALUES('MINT1','volume_decay','','COMPUTED',0.16,?,?,'pool')", (now, now))
    db.execute("INSERT INTO metric_component(mint,metric,horizon,name,value) "
               "VALUES('MINT1','price_change','1h','entry',0.0000012)")
    db.execute("INSERT INTO metric_component(mint,metric,horizon,name,value) "
               "VALUES('MINT1','volume_decay','','v1',96012.0)")
    db.execute("INSERT INTO candle(series_scope,subject,timeframe,bucket_ts,open,high,low,close,volume_usd,"
               "is_closed,retrieved_at,run_id) VALUES('token','MINT1','hour',?,1,2,1,2,100,1,?,'r1')",
               (now, now))

    print(f"  view v_launch_summary -> {db.execute('SELECT mint, s_1h, v_1h, s_24h FROM v_launch_summary').fetchone()}")
    print(f"  view v_volume        -> {db.execute('SELECT mint, v1, v7 FROM v_volume').fetchone()}")
    print(f"  view v_api_budget    -> {db.execute('SELECT calls_last_hour, calls_last_day FROM v_api_budget').fetchone()}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    blocks = load_document_sql()
    print(f"sql blocks: {len(blocks)}")

    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys=ON")
    for i, block in enumerate(blocks, 1):
        try:
            db.executescript(block)
        except sqlite3.Error as e:
            print(f"BLOCK {i} FAILED: {e}")
            for line_no, line in enumerate(block.splitlines(), 1):
                print(f"  {line_no:3d} {line}")
            return 1

    objects = sorted(db.execute(
        "SELECT type||':'||name FROM sqlite_master WHERE type IN ('table','view','index') "
        "AND name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall())
    print(f"objects: {len(objects)}")
    print("  " + ", ".join(o[0] for o in objects))

    _check_constraints(db)
    print("ALL DDL AND INVARIANTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
