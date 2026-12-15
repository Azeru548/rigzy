"""M2 — Solana new-pool discovery.

Retrieves fresh pools from the verified list feeds, validates them, classifies them with the
Phase 1 structural rules and persists raw pool records into the approved schema. It does **not**
resolve canonical pools (M3), fetch candles or compute metrics.

Design points that matter for re-running it:

* **Pagination is page-based only.** ``new_pools`` returns ``meta: {}`` on the live API (M1), so
  the only stop signals are "fewer than 20 rows" and the caller's page/budget bound. ``meta`` is
  never read as a page count.
* **Idempotent by natural key.** ``token`` upserts on ``mint``, ``pool`` on ``address``. A second
  run updates nothing that is already known: ``NULL`` never overwrites a value, ``dex``/quote
  metadata only ever improve, ``relation`` is not reset to ``unknown`` once M3 has set it, and a
  ``launch_ts`` only ever moves earlier.
* **Per-page transactions.** Each page is committed on its own, so a failure on page 3 leaves
  pages 1–2 persisted and the run is recorded as ``partial`` rather than losing everything.
* **Superseded pools stay excluded.** An age/major exclusion is written as
  ``pool.relation='excluded'`` plus a category, and reconciliation never promotes it back.
* **Discovery is not a launch claim.** ``pool.relation`` stays ``unknown`` until M3 resolves the
  canonical pool; only the launched mint, its first-seen creation time and the structural category
  are written here.

CLI::

    python -m backend.jobs.discover                       # new_pools p1-2, megafilter p1-2, trending p1
    python -m backend.jobs.discover --pages 1 --dry-run   # parse and classify, write no pool rows
    python -m backend.jobs.discover --sources new_pools --pages 5 --report var/m2.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from backend.config import DEFAULT_SCHEDULER_DAY_CAP, DEFAULT_SCHEDULER_HOUR_CAP, db_path
from backend.db.migrate import init_db
from backend.jobs.flow import record_observations
from backend.jobs.runlog import claim_run_id
from backend.jobs.pool_records import (
    PAGE_SIZE,
    Classification,
    PoolRecord,
    RejectedPool,
    build_major_index,
    classify,
    frequency_majors,
    parse_page,
)
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import CoinGeckoOnchain, Page
from backend.sources.errors import (
    AuthError,
    BudgetExhausted,
    MissingApiKey,
    SourceError,
)

LOGGER = logging.getLogger("rigzy.discover")

#: Pages per source, from the discovery schedule (spec §5.2): 2 + 2 + 1 = 5 calls per run.
DEFAULT_PAGES: dict[str, int] = {
    "new_pools": 2,
    "megafilter": 2,
    "trending_pools": 1,
}

#: Sources M2 is allowed to page. ``pools`` (volume-ranked) is deliberately absent: it is a list
#: of established markets, and the age filter would discard most of it for a call we can spend
#: on creation-sorted feeds instead.
ALLOWED_SOURCES = tuple(DEFAULT_PAGES)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 3

_OUTCOME_EXIT = {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_FAILED}


def _log(event: str, **fields: object) -> None:
    """One structured line per event. Values are never secrets (no key, no headers)."""
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


# --------------------------------------------------------------------------- #
# options and result
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DiscoveryOptions:
    sources: tuple[str, ...] = ALLOWED_SOURCES
    pages: int | None = None  # per-source override; None uses DEFAULT_PAGES
    max_pages: int = 20  # hard bound on total page requests for one run
    dry_run: bool = False

    def __post_init__(self) -> None:
        unknown = [s for s in self.sources if s not in ALLOWED_SOURCES]
        if unknown:
            raise ValueError(f"unknown discovery source(s): {', '.join(unknown)}")
        if not self.sources:
            raise ValueError("at least one source is required")
        if self.pages is not None and self.pages < 1:
            raise ValueError("pages must be >= 1")
        if self.max_pages < 1:
            raise ValueError("max_pages must be >= 1")

    def pages_for(self, source: str) -> int:
        return self.pages if self.pages is not None else DEFAULT_PAGES[source]


@dataclass
class DiscoveryResult:
    run_id: str
    outcome: str
    started_at: int
    finished_at: int
    dry_run: bool
    counters: dict = field(default_factory=dict)
    sample_pools: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    error: str | None = None

    @property
    def exit_code(self) -> int:
        return _OUTCOME_EXIT[self.outcome]

    @property
    def summary(self) -> str:
        c = self.counters
        sources = c.get("sources", {})
        source_bits = ", ".join(
            f"{name} {info.get('pages', 0)}p/{info.get('rows', 0)}rows"
            for name, info in sources.items()
        )
        cls = c.get("classification", {})
        lines = [
            f"discover {self.run_id}: outcome={self.outcome}"
            + (" (dry-run)" if self.dry_run else ""),
            f"  sources        {source_bits or '-'}",
            f"  pages          {c.get('pages_ok', 0)} ok, {c.get('pages_failed', 0)} failed"
            f" of {c.get('pages_requested', 0)} requested",
            f"  records        {c.get('records', 0)} seen, {c.get('valid', 0)} valid,"
            f" {c.get('invalid', 0)} rejected, {c.get('unresolved', 0)} unresolved",
            f"  pools          {c.get('pools_inserted', 0)} new, {c.get('pools_updated', 0)} updated",
            f"  tokens         {c.get('tokens_inserted', 0)} new, {c.get('tokens_updated', 0)} updated",
            f"  classification candidate {cls.get('candidate', 0)},"
            f" duplicate_pool {cls.get('duplicate_pool', 0)},"
            f" major_asset_pair {cls.get('major_asset_pair', 0)},"
            f" other_exclusion {cls.get('other_exclusion', 0)}",
            f"  api calls      {c.get('calls', 0)} (cache hits {c.get('cache_hits', 0)})"
            f" budget={'exhausted' if c.get('budget_exhausted') else 'ok'}",
            f"  observations   {c.get('flow_inserted', 0)} flow, {c.get('reserve_inserted', 0)}"
            f" reserve ({c.get('flow_skipped_no_pool', 0)} skipped, {c.get('flow_failed', 0)} failed)",
            f"  duration       {(self.finished_at - self.started_at)}s",
        ]
        if c.get("frequency_majors"):
            lines.append(
                "  note           quote-frequency majors (reported, not applied): "
                + ", ".join(c["frequency_majors"][:5])
            )
        if self.error:
            lines.append(f"  error          {self.error}")
        return "\n".join(lines)

    def to_report(self) -> dict:
        """Sanitized run report: counters and record metadata, never the key or raw bodies."""
        return {
            "job": "discover",
            "run_id": self.run_id,
            "outcome": self.outcome,
            "dry_run": self.dry_run,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "budget": {"hour_cap": DEFAULT_SCHEDULER_HOUR_CAP, "day_cap": DEFAULT_SCHEDULER_DAY_CAP},
            "counters": self.counters,
            "error": self.error,
            "rejected": self.rejected[:50],
            "sample_pools": self.sample_pools[:25],
        }


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_run_id(started_at: int, options: DiscoveryOptions) -> str:
    """``discover-<window>-<hash8>`` — deterministic per 30-minute window and option set.

    A crashed run re-entered inside the same window reuses its ``ingest_run`` row instead of
    double-counting, which is the data-model rule (§5).
    """
    window = started_at - (started_at % 1800)
    stamp = datetime.fromtimestamp(window, timezone.utc).strftime("%Y%m%dT%H%MZ")
    digest = hashlib.sha256(
        f"{','.join(options.sources)}|{options.pages}|{options.max_pages}".encode("utf-8")
    ).hexdigest()[:8]
    return f"discover-{stamp}-{digest}"


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
@contextmanager
def _tx(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def _upsert_token(
    conn: sqlite3.Connection,
    mint: str,
    *,
    symbol: str | None,
    name: str | None,
    launch_ts: int,
    state: str,
    now: int,
) -> bool:
    """Insert or refresh a provisional token row. Returns True when it was inserted.

    ``launch_ts`` only ever moves earlier (data model §5) and ``state`` is never downgraded: a
    token M3 has already resolved stays ``RESOLVED``/``OBSERVING``.
    """
    exists = conn.execute("SELECT 1 FROM token WHERE mint = ?", (mint,)).fetchone() is not None
    if not exists:
        conn.execute(
            "INSERT INTO token (mint, symbol, name, launch_ts, launch_day, state, created_at,"
            " updated_at) VALUES (?,?,?,?, strftime('%Y-%m-%d', ?, 'unixepoch'), ?, ?, ?)",
            (mint, symbol, name, launch_ts, launch_ts, state, now, now),
        )
        return True
    conn.execute(
        "UPDATE token SET"
        "  symbol = COALESCE(?, symbol),"
        "  name   = COALESCE(?, name),"
        "  launch_ts  = MIN(launch_ts, ?),"
        "  launch_day = strftime('%Y-%m-%d', MIN(launch_ts, ?), 'unixepoch'),"
        "  updated_at = ?"
        " WHERE mint = ?",
        (symbol, name, launch_ts, launch_ts, now, mint),
    )
    return False


def _upsert_pool(
    conn: sqlite3.Connection,
    record: PoolRecord,
    classification: Classification,
    *,
    token_mint: str,
    excluded: bool,
    now: int,
) -> bool:
    """Insert or refresh one pool row. Returns True when it was inserted.

    On conflict nothing is blanked: ``COALESCE`` keeps richer existing metadata, a quote class
    only upgrades from ``OTHER``, an existing relation (M3's canonical/sibling/expansion) is left
    alone, and an exclusion only ever escalates.
    """
    relation = "excluded" if excluded else "unknown"
    exists = conn.execute("SELECT 1 FROM pool WHERE address = ?", (record.address,)).fetchone()
    if exists is None:
        conn.execute(
            "INSERT INTO pool (address, mint, dex, quote_mint, quote_symbol, quote_class,"
            " created_ts, relation, relation_reason, category, exclusion_reason,"
            " reserve_usd_current, reserve_usd_at, page_index, first_seen_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record.address,
                token_mint,
                record.dex,
                record.quote_mint,
                record.quote_symbol,
                classification.quote_class,
                record.created_ts,
                relation,
                None,
                classification.category,
                classification.exclusion_reason,
                record.reserve_usd,
                now if record.reserve_usd is not None else None,
                record.page_index,
                now,
                now,
            ),
        )
        return True

    conn.execute(
        "UPDATE pool SET"
        "  dex = COALESCE(?, dex),"
        "  quote_mint = COALESCE(?, quote_mint),"
        "  quote_symbol = COALESCE(?, quote_symbol),"
        "  quote_class = CASE WHEN ? <> 'OTHER' THEN ? ELSE quote_class END,"
        "  relation = CASE WHEN relation = 'unknown' AND ? = 'excluded' THEN 'excluded'"
        "                  ELSE relation END,"
        "  category = COALESCE(category, ?),"
        "  exclusion_reason = COALESCE(exclusion_reason, ?),"
        "  reserve_usd_current = COALESCE(?, reserve_usd_current),"
        "  reserve_usd_at = CASE WHEN ? IS NOT NULL THEN ? ELSE reserve_usd_at END,"
        "  page_index = ?,"
        "  updated_at = ?"
        " WHERE address = ?",
        (
            record.dex,
            record.quote_mint,
            record.quote_symbol,
            classification.quote_class,
            classification.quote_class,
            relation,
            classification.category,
            classification.exclusion_reason,
            record.reserve_usd,
            record.reserve_usd,
            now,
            record.page_index,
            now,
            record.address,
        ),
    )
    return False


def _set_flag(conn: sqlite3.Connection, mint: str, flag: str, detail: str, now: int) -> None:
    conn.execute(
        "INSERT INTO token_flag (mint, flag, detail, first_seen_at, last_seen_at)"
        " VALUES (?,?,?,?,?)"
        " ON CONFLICT(mint, flag) DO UPDATE SET"
        "   detail = excluded.detail, last_seen_at = excluded.last_seen_at",
        (mint, flag, detail, now, now),
    )


def _classification_counts(conn: sqlite3.Connection, mints: set[str]) -> dict[str, int]:
    """Current per-category pool counts for the mints this run touched.

    Reading the persisted state (instead of tallying page by page) keeps the counters identical
    on a repeat run, and correct when a pool appears on more than one page.
    """
    ordered = sorted(mints)
    counts: dict[str, int] = {
        "candidate": 0,
        "duplicate_pool": 0,
        "major_asset_pair": 0,
        "other_exclusion": 0,
    }
    for start in range(0, len(ordered), 500):
        chunk = ordered[start : start + 500]
        placeholders = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"SELECT category, count(*) AS n FROM pool WHERE mint IN ({placeholders})"
            " GROUP BY category",
            chunk,
        ).fetchall()
        for row in rows:
            key = row["category"] or "other_exclusion"
            counts[key] = counts.get(key, 0) + int(row["n"])
    return counts


def _reconcile(conn: sqlite3.Connection, mints: set[str], *, now: int) -> None:
    """Re-derive per-mint facts after a page is written.

    The earliest pool (``created_ts``, ties by address — the deterministic rule in invariant I4)
    is the candidate; every other pool of the same mint is a ``duplicate_pool`` market record,
    never a second launch. Excluded pools (major pair / older than 30d) are not eligible to be
    the candidate and are never promoted back.
    """
    for mint in sorted(mints):
        rows = conn.execute(
            "SELECT address, created_ts, relation, category FROM pool"
            " WHERE mint = ? ORDER BY created_ts ASC, address ASC",
            (mint,),
        ).fetchall()
        if not rows:
            continue
        eligible = [r for r in rows if r["relation"] != "excluded"]
        earliest = eligible[0]["address"] if eligible else None

        # P10: once resolution has chosen a canonical pool, the category follows that choice.
        # Resolution breaks a timestamp tie by volume, discovery by address, so re-deriving the
        # label here would mark the resolved canonical pool as a duplicate (2 tokens had this).
        chosen = conn.execute(
            "SELECT canonical_pool FROM token WHERE mint = ?", (mint,)
        ).fetchone()
        canonical = chosen["canonical_pool"] if chosen is not None else None

        for row in rows:
            if row["relation"] == "excluded":
                continue
            if canonical is not None:
                category = "candidate" if row["address"] == canonical else "duplicate_pool"
            else:
                category = "candidate" if row["address"] == earliest else "duplicate_pool"
            if row["category"] != category:
                conn.execute(
                    "UPDATE pool SET category = ?, exclusion_reason = ?, updated_at = ?"
                    " WHERE address = ?",
                    (
                        category,
                        None if category == "candidate" else "later_pool_for_mint",
                        now,
                        row["address"],
                    ),
                )

        pool_ts = min(r["created_ts"] for r in (eligible or rows))
        conn.execute(
            "UPDATE token SET launch_ts = MIN(launch_ts, ?),"
            " launch_day = strftime('%Y-%m-%d', MIN(launch_ts, ?), 'unixepoch'),"
            " updated_at = ? WHERE mint = ?",
            (pool_ts, pool_ts, now, mint),
        )

        # A token whose every known pool is excluded is not a launch event. A token that gains an
        # eligible pool again is un-excluded, but only if discovery excluded it (never a
        # quarantine set by another job).
        flagged = conn.execute(
            "SELECT 1 FROM token_flag WHERE mint = ? AND flag = 'discovery_excluded'", (mint,)
        ).fetchone()
        if eligible:
            if flagged is not None:
                conn.execute(
                    "DELETE FROM token_flag WHERE mint = ? AND flag = 'discovery_excluded'", (mint,)
                )
                conn.execute(
                    "UPDATE token SET state = 'DISCOVERED', updated_at = ?"
                    " WHERE mint = ? AND state = 'EXCLUDED'",
                    (now, mint),
                )
        else:
            reason = (
                "both_legs_major"
                if any(r["category"] == "major_asset_pair" for r in rows)
                else "pool_older_than_30d"
            )
            _set_flag(conn, mint, "discovery_excluded", reason, now)
            conn.execute(
                "UPDATE token SET state = 'EXCLUDED', updated_at = ?"
                " WHERE mint = ? AND state = 'DISCOVERED'",
                (now, mint),
            )


def _persist_page(
    conn: sqlite3.Connection,
    entries: list[tuple[PoolRecord, Classification]],
    *,
    now: int,
) -> dict[str, int]:
    """Write one page of classified records in a single transaction."""
    counts = {
        "pools_inserted": 0,
        "pools_updated": 0,
        "tokens_inserted": 0,
        "tokens_updated": 0,
    }
    touched: set[str] = set()
    with _tx(conn):
        for record, classification in entries:
            token_mint = classification.anchor_mint
            assert token_mint is not None  # guaranteed by the caller
            excluded = classification.category != "candidate"
            state = "EXCLUDED" if classification.category == "major_asset_pair" else "DISCOVERED"
            if _upsert_token(
                conn,
                token_mint,
                symbol=classification.token_symbol,
                name=classification.token_name,
                launch_ts=record.created_ts,
                state=state,
                now=now,
            ):
                counts["tokens_inserted"] += 1
            else:
                counts["tokens_updated"] += 1
            if _upsert_pool(
                conn,
                record,
                classification,
                token_mint=token_mint,
                excluded=excluded,
                now=now,
            ):
                counts["pools_inserted"] += 1
            else:
                counts["pools_updated"] += 1
            touched.add(token_mint)

        _reconcile(conn, touched, now=now)
    return counts


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def _fetch_page(api: CoinGeckoOnchain, source: str, page: int) -> Page:
    if source == "new_pools":
        return api.new_pools(page)
    if source == "megafilter":
        return api.megafilter(page)
    if source == "trending_pools":
        return api.trending_pools(page)
    raise ValueError(f"unsupported discovery source {source!r}")


def _sample(record: PoolRecord, classification: Classification) -> dict:
    return {
        "address": record.address,
        "dex": record.dex,
        "launched_mint": classification.launched_mint or record.base_mint,
        "direction": classification.direction,
        "quote_mint": record.quote_mint,
        "quote_class": classification.quote_class,
        "pool_created_at": _iso(record.created_ts),
        "category": classification.category,
        "source": record.source,
        "page": record.page_index,
    }


def run_discovery(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    options: DiscoveryOptions | None = None,
    *,
    now: int | None = None,
    run_id: str | None = None,
) -> DiscoveryResult:
    """Run one bounded discovery pass.

    ``now`` is the reference epoch for age classification and for the run timestamps (tests pass
    a fixed value). Pages are committed one at a time; any page failure leaves earlier pages
    persisted and marks the run ``partial``.
    """
    options = options or DiscoveryOptions()
    started = int(now if now is not None else time.time())
    run_id = claim_run_id(conn, run_id or make_run_id(started, options))
    if getattr(api.client, "run_id", run_id) != run_id:
        api.client.set_run_id(run_id)

    counters: dict = {
        "sources": {},
        "pages_requested": 0,
        "pages_ok": 0,
        "pages_failed": 0,
        "records": 0,
        "valid": 0,
        "invalid": 0,
        "unresolved": 0,
        "pools_inserted": 0,
        "pools_updated": 0,
        "tokens_inserted": 0,
        "tokens_updated": 0,
        "classification": {
            "candidate": 0,
            "duplicate_pool": 0,
            "major_asset_pair": 0,
            "other_exclusion": 0,
        },
        "calls": 0,
        "cache_hits": 0,
        "budget_exhausted": False,
        "dry_run": options.dry_run,
        "frequency_majors": [],
        "flow_inserted": 0,
        "reserve_inserted": 0,
        "flow_skipped_no_pool": 0,
        "flow_failed": 0,
    }
    result = DiscoveryResult(
        run_id=run_id,
        outcome="failed",
        started_at=started,
        finished_at=started,
        dry_run=options.dry_run,
        counters=counters,
    )
    frequency_seen: set[str] = set()
    touched: set[str] = set()
    pages_started = 0
    fatal: str | None = None
    stopped = False

    # The run row is written even for a dry run: the dry run still spent real API calls, and the
    # ledger's ``run_id`` must resolve. It persists no token or pool rows.
    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome, counters)"
        " VALUES (?, 'discover', ?, 'running', '{}')"
        " ON CONFLICT(run_id) DO UPDATE SET started_at = excluded.started_at,"
        " finished_at = NULL, outcome = 'running', counters = '{}', error = NULL",
        (run_id, started),
    )

    for source in options.sources:
        planned = options.pages_for(source)
        counters["sources"][source] = {"pages": 0, "rows": 0, "failed_pages": 0}
        for page_index in range(1, planned + 1):
            if pages_started >= options.max_pages:
                _log("max_pages_reached", source=source, page=page_index,
                     max_pages=options.max_pages)
                break
            pages_started += 1
            counters["pages_requested"] += 1
            try:
                page = _fetch_page(api, source, page_index)
            except BudgetExhausted as exc:
                counters["budget_exhausted"] = True
                stopped = True
                _log("budget_exhausted", source=source, page=page_index, detail=str(exc))
                break
            except AuthError as exc:
                fatal = str(exc)
                _log("auth_failed", source=source, page=page_index, detail=str(exc))
                break
            except SourceError as exc:
                counters["pages_failed"] += 1
                counters["sources"][source]["failed_pages"] += 1
                _log("page_failed", source=source, page=page_index, detail=str(exc))
                break

            counters["pages_ok"] += 1
            counters["sources"][source]["pages"] += 1
            counters["sources"][source]["rows"] += len(page.items)

            body = page.response.body if page.response is not None else {"data": page.items}
            try:
                records, rejects = parse_page(
                    body, source=source, page_index=page_index, now=started
                )
            except SourceError as exc:
                counters["pages_failed"] += 1
                counters["sources"][source]["failed_pages"] += 1
                _log("page_unparseable", source=source, page=page_index, detail=str(exc))
                break

            counters["records"] += len(page.items)
            counters["valid"] += len(records)
            counters["invalid"] += len(rejects)
            for reject in rejects:
                result.rejected.append(
                    {
                        "address": reject.address,
                        "reason": reject.reason,
                        "source": reject.source,
                        "page": reject.page_index,
                    }
                )
                _log("record_rejected", reason=reject.reason, address=reject.address,
                     source=reject.source, page=reject.page_index)

            majors = build_major_index(records)
            frequency_seen.update(frequency_majors(records, majors))

            entries: list[tuple[PoolRecord, Classification]] = []
            for record in records:
                classification = classify(record, majors, now=started)
                if not classification.persistable:
                    counters["unresolved"] += 1
                    result.rejected.append(
                        {
                            "address": record.address,
                            "reason": classification.unresolved_reason or "unresolved",
                            "source": record.source,
                            "page": record.page_index,
                        }
                    )
                    _log("record_unresolved", reason=classification.unresolved_reason,
                         address=record.address, source=record.source, page=record.page_index)
                    continue
                entries.append((record, classification))
                if len(result.sample_pools) < 25:
                    result.sample_pools.append(_sample(record, classification))

            _log("page_parsed", source=source, page=page_index, rows=len(page.items),
                 valid=len(records), rejected=len(rejects),
                 persistable=len(entries), dry_run=options.dry_run)

            if options.dry_run:
                applied = {
                    "pools_inserted": 0, "pools_updated": 0,
                    "tokens_inserted": 0, "tokens_updated": 0,
                }
                for _, classification in entries:
                    if classification.category:
                        counters["classification"][classification.category] += 1
            else:
                applied = _persist_page(conn, entries, now=started)
                touched.update(
                    classification.anchor_mint
                    for _, classification in entries
                    if classification.anchor_mint
                )
                # P2: record the rolling flow and reserve values this same body carries. The
                # call is guarded and its own transaction, so a failure cannot undo the page.
                observed_ts = (
                    int(page.response.fetched_at) if page.response is not None else started
                )
                record_observations(
                    conn,
                    page.items,
                    source=source,
                    observed_ts=observed_ts,
                    retrieved_at=started,
                    counters=counters,
                )

            for key in ("pools_inserted", "pools_updated", "tokens_inserted", "tokens_updated"):
                counters[key] += applied.get(key, 0)

            if len(page.items) < PAGE_SIZE:
                # Short page = last page. ``meta`` is empty on this API and is never consulted.
                break

        if fatal is not None or stopped:
            break

    counters["frequency_majors"] = sorted(frequency_seen)
    if not options.dry_run and touched:
        counters["classification"] = _classification_counts(conn, touched)

    row = conn.execute(
        "SELECT COALESCE(SUM(cache_hit = 0), 0) AS calls,"
        " COALESCE(SUM(cache_hit = 1), 0) AS hits"
        " FROM api_request WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    counters["calls"] = int(row["calls"])
    counters["cache_hits"] = int(row["hits"])

    finished = int(now if now is not None else time.time())
    if fatal is not None or (counters["pages_ok"] == 0 and counters["pages_requested"] > 0):
        outcome = "failed"
    elif counters["pages_failed"] or counters["budget_exhausted"]:
        outcome = "partial"
    else:
        outcome = "ok"

    result.outcome = outcome
    result.finished_at = finished
    result.error = fatal

    conn.execute(
        "UPDATE ingest_run SET finished_at = ?, outcome = ?, counters = ?, error = ?"
        " WHERE run_id = ?",
        (
            finished,
            outcome,
            json.dumps(counters, sort_keys=True),
            fatal,
            run_id,
        ),
    )

    _log(
        "run_finished",
        run_id=run_id,
        outcome=outcome,
        pages_ok=counters["pages_ok"],
        pages_failed=counters["pages_failed"],
        records=counters["records"],
        dry_run=options.dry_run,
        error=fatal,
    )
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.discover",
        description="Rigzy M2 — discover new Solana pools (bounded, idempotent).",
        epilog=(
            "exit codes: 0 success, 3 partial (some pages failed or the budget stopped the run), "
            "1 failed (no page succeeded, auth error or configuration error)"
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument(
        "--sources",
        default=",".join(ALLOWED_SOURCES),
        help=f"comma-separated sources ({', '.join(ALLOWED_SOURCES)})",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=None,
        help="pages per source (default: new_pools 2, megafilter 2, trending_pools 1)",
    )
    parser.add_argument(
        "--max-pages", type=int, default=20, help="hard cap on total page requests (default: 20)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="parse, validate and classify without writing token/pool rows",
    )
    parser.add_argument("--report", default=None, help="write a sanitized JSON run report here")
    parser.add_argument("--run-id", default=None, help="override the deterministic run id")
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )

    sources = tuple(s.strip() for s in args.sources.split(",") if s.strip())
    try:
        options = DiscoveryOptions(
            sources=sources,
            pages=args.pages,
            max_pages=args.max_pages,
            dry_run=args.dry_run,
        )
    except ValueError as exc:
        print(f"discover: {exc}", file=sys.stderr)
        return EXIT_FAILED

    started = int(time.time())
    run_id = args.run_id or make_run_id(started, options)
    path = Path(args.db) if args.db else db_path()

    conn = None
    client = None
    try:
        conn = init_db(path)
        client = CoinGeckoClient(ClientConfig.from_env(scheduled=True), conn, run_id=run_id)
        result = run_discovery(
            conn, CoinGeckoOnchain(client), options, now=started, run_id=run_id
        )
    except (MissingApiKey, SourceError) as exc:
        print(f"discover: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except sqlite3.Error as exc:
        print(f"discover: database error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        if client is not None:
            client.close()
        if conn is not None:
            conn.close()

    print(result.summary)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(result.to_report(), indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        print(f"report written to {report_path}")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
