"""M3 — token resolution and canonical launch-pool selection.

For each discovered mint: fetch ``tokens/{mint}/pools`` (paged, 20/page, 80-pool floor observed in
Phase 1), union the result with the pools discovery already stored, apply the Phase 1 §4.4 rule and
write the canonical pool plus sibling/expansion relations in one transaction per mint.

What this job deliberately does *not* do:

* **It never guesses.** A pool with no creation timestamp is not ordered, and a token whose
  pagination stopped at the page cap is not called HIGH confidence. Incomplete history is recorded
  as incomplete, never as proof that the earliest pool seen is the real launch pool.
* **It never uses a symbol.** Selection is keyed on pool address only.
* **It never promotes an excluded pool.** A pool discovery marked ``relation='excluded'`` (major
  market pair, or older than 30 days) is not a canonical candidate and is left untouched.
* **It never downgrades.** ``identity_confidence`` only rises, a token in ``OBSERVING``/``FROZEN``
  stays there, and ``launch_ts`` only moves earlier when real history is found.
* **An incomplete list is resumed, not abandoned (P8).** A mint whose pool list was cut at the
  page cap carries a ``pool_list_resume`` flag, so a later run continues at the next page (the
  earlier pages are already stored, and cached for 6 h) until the list ends or the hard cap of
  20 pages is reached.

Per-mint outcomes (each one explicit, counted and reported):

======================  ==========================================================
``resolved``            canonical pool chosen, pagination complete, no rejected pool
``resolved_incomplete`` canonical pool chosen, but history is a floor (page cap) or a
                        pool in the list was unusable
``no_pools``            the endpoint returned no pools for the mint
``no_eligible_pools``   pools came back, none could be ordered/used (no timestamp,
                        or every pool is excluded)
``api_failure``         the request failed after the client's retries
``budget_exhausted``    the call cap stopped the run (the client fails closed)
``not_observed``        an explicitly requested mint is not in the database
``write_failed``        a database error rolled the mint's transaction back

CLI::

    python -m backend.jobs.resolve                      # every mint that needs resolving
    python -m backend.jobs.resolve --mint <MINT>        # one mint (repeatable)
    python -m backend.jobs.resolve --dry-run --report var/m3.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from backend.config import DEFAULT_SCHEDULER_DAY_CAP, DEFAULT_SCHEDULER_HOUR_CAP, db_path
from backend.db.migrate import init_db
from backend.jobs.flow import record_observations
from backend.jobs.canonical import (
    PoolCandidate,
    classify_relations,
    relation_reason,
    select_canonical,
)
from backend.jobs.runlog import claim_run_id, ledger_counts
from backend.jobs.runlog import set_flag as _set_flag
from backend.jobs.runlog import tx as _tx
from backend.jobs.pool_records import (
    PAGE_SIZE,
    PoolRecord,
    RejectedPool,
    parse_page,
    quote_class_of,
)
from backend.sources.client import ClientConfig, CoinGeckoClient
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.endpoints import InvalidIdentifier, validate_identifier
from backend.sources.errors import (
    AuthError,
    BudgetExhausted,
    MissingApiKey,
    SourceError,
)

LOGGER = logging.getLogger("rigzy.resolve")

#: Phase 1 observed a floor of 80 pools per mint (4 pages of 20). Paging past that is unbounded
#: cost for a token whose true pool count is unknown anyway; the cap is recorded, not hidden.
DEFAULT_MAX_PAGES = 4

#: Absolute bound on how far one mint's pool list may be followed across runs (400 pools).
#: Without it, a mint with an enormous list would be resumed forever.
DEFAULT_PAGE_HARD_CAP = 20

#: ``pool_list_truncated`` is the published floor. Its detail says whether the list continues:
#: ``next_page=N`` means a later run resumes at page N; a detail without that prefix (the hard cap)
#: means the list is closed for good. The flag vocabulary is fixed by a schema CHECK, so the resume
#: state travels in the detail rather than in a second flag.
TRUNCATED_FLAG = "pool_list_truncated"
RESUME_PREFIX = "next_page="

#: ``newest launches first`` is the useful order: they are the tokens metrics will need soonest.
#:
#: A mint whose list was cut at the page cap is selected again through its resume flag. Without
#: that, an incomplete pool list was never looked at twice: the token was already RESOLVED and had
#: no ``unknown`` pool left (P8 change).
#: A truncated pool list is selected again while its flag is resumable. The new detail starts
#: with ``next_page=``; ``stopped at`` is the pre-P8 detail, resumed from the highest stored page.
#: A hard-cap detail matches neither, so a list that cannot progress is not selected forever.
RESUMABLE_FLAG_SQL = (
    "EXISTS (SELECT 1 FROM token_flag f WHERE f.mint = t.mint"
    " AND f.flag = 'pool_list_truncated'"
    " AND (f.detail LIKE 'next_page=%' OR f.detail LIKE 'stopped at%'))"
)

WORK_SQL = f"""
SELECT t.mint
FROM token t
WHERE t.state IN ('DISCOVERED', 'RESOLVED', 'OBSERVING')
  AND (
       t.state = 'DISCOVERED'
       OR EXISTS (SELECT 1 FROM pool p WHERE p.mint = t.mint AND p.relation = 'unknown')
       OR {RESUMABLE_FLAG_SQL}
  )
ORDER BY t.launch_ts DESC, t.mint ASC
"""

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 3

_OUTCOME_EXIT = {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_FAILED}

_CONFIDENCE_RANK = {None: 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


# --------------------------------------------------------------------------- #
# options / result
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ResolveOptions:
    mints: tuple[str, ...] | None = None  # None -> every mint that needs resolving
    max_pages: int = DEFAULT_MAX_PAGES
    dry_run: bool = False

    def __post_init__(self) -> None:
        if self.max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        if self.mints is not None:
            if not self.mints:
                raise ValueError("at least one mint is required")
            for mint in self.mints:
                validate_identifier(mint, "mint")


@dataclass
class MintResult:
    """One mint's outcome. ``status`` is the vocabulary documented in the module docstring."""

    mint: str
    status: str
    detail: str | None = None
    pools_fetched: int = 0
    pools_valid: int = 0
    pools_rejected: int = 0
    pages: int = 0
    truncated: bool = False
    canonical_pool: str | None = None
    launch_ts: int | None = None
    confidence: str | None = None
    siblings: int = 0
    expansions: int = 0
    canonical_changed: bool = False
    launch_ts_corrected: bool = False
    inserted: int = 0
    updated: int = 0

    @property
    def resolved(self) -> bool:
        return self.status in ("resolved", "resolved_incomplete")

    @property
    def complete(self) -> bool:
        return self.status == "resolved"

    def as_report_row(self) -> dict:
        return {
            "mint": self.mint,
            "status": self.status,
            "detail": self.detail,
            "canonical_pool": self.canonical_pool,
            "launch_ts": _iso(self.launch_ts) if self.launch_ts else None,
            "identity_confidence": self.confidence,
            "pages": self.pages,
            "truncated": self.truncated,
            "pools": self.pools_valid,
            "rejected": self.pools_rejected,
            "siblings": self.siblings,
            "expansions": self.expansions,
            "canonical_changed": self.canonical_changed,
            "launch_ts_corrected": self.launch_ts_corrected,
        }


@dataclass
class ResolveResult:
    run_id: str
    outcome: str
    started_at: int
    finished_at: int
    dry_run: bool
    counters: dict = field(default_factory=dict)
    mints: list[MintResult] = field(default_factory=list)
    error: str | None = None

    @property
    def exit_code(self) -> int:
        return _OUTCOME_EXIT[self.outcome]

    @property
    def summary(self) -> str:
        c = self.counters
        conf = c.get("confidence", {})
        lines = [
            f"resolve {self.run_id}: outcome={self.outcome}"
            + (" (dry-run)" if self.dry_run else ""),
            f"  mints          {c.get('mints_resolved', 0)} resolved,"
            f" {c.get('mints_incomplete', 0)} incomplete,"
            f" {c.get('mints_no_pools', 0)} no pools,"
            f" {c.get('mints_failed', 0)} failed of {c.get('mints_considered', 0)}"
            f" ({c.get('mints_resumed', 0)} resumed past the page cap)",
            f"  pools          {c.get('pools_fetched', 0)} fetched,"
            f" {c.get('pools_inserted', 0)} new, {c.get('pools_updated', 0)} updated,"
            f" {c.get('pools_rejected', 0)} rejected",
            f"  relations      canonical {c.get('canonical', 0)},"
            f" sibling {c.get('sibling', 0)}, expansion {c.get('expansion', 0)}",
            f"  corrected      {c.get('launch_ts_corrected', 0)} launch_ts,"
            f" {c.get('canonical_changed', 0)} canonical pool",
            f"  confidence     HIGH {conf.get('HIGH', 0)}, MEDIUM {conf.get('MEDIUM', 0)},"
            f" LOW {conf.get('LOW', 0)}",
            f"  api calls      {c.get('api_calls', 0)} (cache hits {c.get('cache_hits', 0)})"
            f" budget={'exhausted' if c.get('budget_exhausted') else 'ok'}",
            f"  observations   {c.get('flow_inserted', 0)} flow, {c.get('reserve_inserted', 0)}"
            f" reserve ({c.get('flow_skipped_no_pool', 0)} skipped, {c.get('flow_failed', 0)} failed)",
            f"  duration       {self.finished_at - self.started_at}s",
        ]
        if self.error:
            lines.append(f"  error          {self.error}")
        return "\n".join(lines)

    def to_report(self) -> dict:
        """Sanitized run report: no key, no raw bodies, no response headers."""
        return {
            "job": "resolve",
            "run_id": self.run_id,
            "outcome": self.outcome,
            "dry_run": self.dry_run,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "budget": {"hour_cap": DEFAULT_SCHEDULER_HOUR_CAP, "day_cap": DEFAULT_SCHEDULER_DAY_CAP},
            "counters": self.counters,
            "error": self.error,
            "mints": [m.as_report_row() for m in self.mints[:25]],
        }


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_run_id(started_at: int, options: ResolveOptions) -> str:
    """``resolve-<window>-<hash8>``; deterministic per 30-minute window and option set."""
    window = started_at - (started_at % 1800)
    stamp = datetime.fromtimestamp(window, timezone.utc).strftime("%Y%m%dT%H%MZ")
    key = ",".join(options.mints) if options.mints else "all"
    digest = hashlib.sha256(f"{key}|{options.max_pages}".encode("utf-8")).hexdigest()[:8]
    return f"resolve-{stamp}-{digest}"


# --------------------------------------------------------------------------- #
# planning (no writes)
# --------------------------------------------------------------------------- #
@dataclass
class MintPlan:
    mint: str
    status: str
    candidates: dict[str, PoolCandidate]
    canonical: PoolCandidate | None
    relations: dict[str, str]
    fetched: dict[str, PoolRecord]
    confidence: str | None
    detail: str | None
    truncated: bool
    rejected: int
    siblings: int
    expansions: int
    pages: int


def _is_missing_timestamp(reject: RejectedPool) -> bool:
    return reject.reason in ("invalid_created_at", "future_created_at")


def plan_mint(
    conn: sqlite3.Connection,
    mint: str,
    *,
    records: list[PoolRecord],
    rejects: list[RejectedPool],
    truncated: bool,
    pages: int,
) -> MintPlan:
    """Union the fetched pools with the stored ones and apply the Phase 1 rule.

    Spec §4.1 step 5: ``pools(mint) := tokens/{mint}/pools pages 1..N ∪ already-known pools``.
    A pool discovery found before this call can be the real launch pool even when the endpoint
    does not return it, so the stored rows are candidates too (with unknown volume, which only
    matters for a tie).
    """
    existing = {
        row["address"]: row
        for row in conn.execute(
            "SELECT address, created_ts, relation, category FROM pool WHERE mint = ?", (mint,)
        )
    }
    excluded = {addr for addr, row in existing.items() if row["relation"] == "excluded"}

    candidates: dict[str, PoolCandidate] = {}
    fetched: dict[str, PoolRecord] = {}
    conflicts = 0
    for record in records:
        owner = conn.execute(
            "SELECT mint FROM pool WHERE address = ?", (record.address,)
        ).fetchone()
        if owner is not None and owner["mint"] != mint:
            # The pool is already attached to another token; re-pointing it here would corrupt
            # that token's canonical pool. Leave it and report the conflict.
            conflicts += 1
            continue
        fetched[record.address] = record
        if record.address in excluded:
            continue
        candidates[record.address] = PoolCandidate(
            record.address, record.created_ts, record.volume_h24
        )

    for address, row in existing.items():
        if address in excluded:
            continue
        candidates.setdefault(
            address, PoolCandidate(address, row["created_ts"], None)
        )

    canonical = select_canonical(list(candidates.values()))
    relations = classify_relations(list(candidates.values()), canonical) if canonical else {}

    siblings = sum(1 for rel in relations.values() if rel == "sibling")
    expansions = sum(1 for rel in relations.values() if rel == "expansion")

    rejected = len(rejects)
    missing_ts = sum(1 for reject in rejects if _is_missing_timestamp(reject))
    detail_bits: list[str] = []
    if truncated:
        detail_bits.append(f"page_cap_reached_after_{pages}_pages")
    if rejected:
        detail_bits.append(f"{rejected}_pool(s)_rejected")
    if missing_ts:
        detail_bits.append(f"{missing_ts}_missing_created_at")
    if conflicts:
        detail_bits.append(f"{conflicts}_pool(s)_owned_by_another_mint")

    if canonical is None:
        status = "no_eligible_pools"
        confidence = "LOW" if candidates or records else None
    elif truncated or rejected:
        status = "resolved_incomplete"
        on_first_page = canonical.address in {
            rec.address for rec in fetched.values() if rec.page_index == 1
        }
        # Phase 1 §4.2: a capped list gives MEDIUM only when the chosen pool is on page 1 and
        # nothing in the list was unusable; any rejected record drops it to LOW.
        confidence = "MEDIUM" if on_first_page and not rejected else "LOW"
    else:
        status = "resolved"
        confidence = "HIGH"

    return MintPlan(
        mint=mint,
        status=status,
        candidates=candidates,
        canonical=canonical,
        relations=relations,
        fetched=fetched,
        confidence=confidence,
        detail="; ".join(detail_bits) or None,
        truncated=truncated,
        rejected=rejected,
        siblings=siblings,
        expansions=expansions,
        pages=pages,
    )


# --------------------------------------------------------------------------- #
# writes
# --------------------------------------------------------------------------- #
def _upsert_pool_row(
    conn: sqlite3.Connection,
    record: PoolRecord,
    *,
    mint: str,
    relation: str,
    reason: str | None,
    category: str,
    now: int,
) -> bool:
    """Insert or refresh one pool; returns True when the row is new.

    An existing ``excluded`` relation is preserved: discovery's exclusion is a verdict, not a
    guess, and resolution must not resurrect a major pair or an established market.
    """
    quote_class = quote_class_of(record.quote_mint, record.quote_symbol)
    exists = conn.execute("SELECT 1 FROM pool WHERE address = ?", (record.address,)).fetchone()
    if exists is None:
        conn.execute(
            "INSERT INTO pool (address, mint, dex, quote_mint, quote_symbol, quote_class,"
            " created_ts, relation, relation_reason, category, exclusion_reason,"
            " reserve_usd_current, reserve_usd_at, page_index, first_seen_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record.address,
                mint,
                record.dex,
                record.quote_mint,
                record.quote_symbol,
                quote_class,
                record.created_ts,
                relation,
                reason,
                category,
                None if category == "candidate" else "not_earliest_pool_for_mint",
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
        "  relation = CASE WHEN relation = 'excluded' THEN 'excluded' ELSE ? END,"
        "  relation_reason = CASE WHEN relation = 'excluded' THEN relation_reason ELSE ? END,"
        "  category = CASE WHEN relation = 'excluded' THEN category ELSE ? END,"
        "  exclusion_reason = CASE WHEN relation = 'excluded' THEN exclusion_reason ELSE ? END,"
        "  reserve_usd_current = COALESCE(?, reserve_usd_current),"
        "  reserve_usd_at = CASE WHEN ? IS NOT NULL THEN ? ELSE reserve_usd_at END,"
        "  page_index = ?,"
        "  updated_at = ?"
        " WHERE address = ?",
        (
            record.dex,
            record.quote_mint,
            record.quote_symbol,
            quote_class,
            quote_class,
            relation,
            reason,
            category,
            None if category == "candidate" else "not_earliest_pool_for_mint",
            record.reserve_usd,
            record.reserve_usd,
            now,
            record.page_index,
            now,
            record.address,
        ),
    )
    return False


def _raise_confidence(current: str | None, proposed: str | None) -> str | None:
    """Confidence only ever improves: a later LOW never erases an earlier HIGH."""
    if proposed is None:
        return current
    if _CONFIDENCE_RANK[proposed] >= _CONFIDENCE_RANK[current]:
        return proposed
    return current


def _apply_plan(conn: sqlite3.Connection, plan: MintPlan, *, now: int) -> MintResult:
    """Write one mint's resolution in a single transaction (pools, token, flags)."""
    result = MintResult(
        mint=plan.mint,
        status=plan.status,
        detail=plan.detail,
        pools_fetched=len(plan.fetched),
        pools_valid=len(plan.fetched),
        pools_rejected=plan.rejected,
        truncated=plan.truncated,
        siblings=plan.siblings,
        expansions=plan.expansions,
        confidence=plan.confidence,
        pages=plan.pages,
    )
    if plan.canonical is None:
        # Nothing can be ordered, so nothing is written: assigning a canonical pool here would be
        # a guess, and the token stays DISCOVERED for the next run.
        return result

    # The canonical pool may share its timestamp with another pool; when it does, the run's
    # report can only show the winner, so the reason records that a tie was broken (by volume,
    # which the schema has no column for).
    tied = any(
        candidate.address != plan.canonical.address
        and candidate.created_ts == plan.canonical.created_ts
        for candidate in plan.candidates.values()
    )
    canonical_reason = "earliest_created;volume_tie" if tied else "earliest_created"

    with _tx(conn):
        for address, record in plan.fetched.items():
            relation = plan.relations.get(address, "expansion")
            category = "candidate" if relation == "canonical" else "duplicate_pool"
            if _upsert_pool_row(
                conn,
                record,
                mint=plan.mint,
                relation=relation,
                reason=canonical_reason if relation == "canonical" else relation_reason(relation),
                category=category,
                now=now,
            ):
                result.inserted += 1
            else:
                result.updated += 1

        # Stored pools the endpoint did not return still get their relation corrected, so no row
        # is left at 'unknown' (which is what the work list looks for).
        for address, relation in plan.relations.items():
            if address in plan.fetched:
                continue
            conn.execute(
                "UPDATE pool SET relation = ?, relation_reason = ?,"
                " category = CASE WHEN relation = 'excluded' THEN category ELSE ? END,"
                " exclusion_reason = CASE WHEN relation = 'excluded' THEN exclusion_reason"
                "                        ELSE ? END,"
                " updated_at = ?"
                " WHERE address = ? AND relation <> 'excluded'",
                (
                    relation,
                    canonical_reason if relation == "canonical" else relation_reason(relation),
                    "candidate" if relation == "canonical" else "duplicate_pool",
                    None if relation == "canonical" else "not_earliest_pool_for_mint",
                    now,
                    address,
                ),
            )

        canonical = plan.canonical
        row = conn.execute(
            "SELECT launch_ts, canonical_pool, identity_confidence FROM token WHERE mint = ?",
            (plan.mint,),
        ).fetchone()
        previous_launch_ts = int(row["launch_ts"])
        result.launch_ts = canonical.created_ts
        result.canonical_pool = canonical.address
        result.canonical_changed = row["canonical_pool"] != canonical.address
        result.launch_ts_corrected = canonical.created_ts < previous_launch_ts
        confidence = _raise_confidence(row["identity_confidence"], plan.confidence)
        result.confidence = confidence

        conn.execute(
            "UPDATE token SET"
            "  canonical_pool = ?,"
            "  canonical_source = 'earliest_created',"
            "  launch_ts = MIN(launch_ts, ?),"
            "  launch_day = strftime('%Y-%m-%d', MIN(launch_ts, ?), 'unixepoch'),"
            "  identity_confidence = ?,"
            "  state = CASE WHEN state = 'DISCOVERED' THEN 'RESOLVED' ELSE state END,"
            "  updated_at = ?"
            " WHERE mint = ?",
            (canonical.address, canonical.created_ts, canonical.created_ts, confidence, now,
             plan.mint),
        )

        # Flags are written last inside the transaction: a failure here rolls the canonical
        # assignment back with everything else, never leaving a half-resolved mint.
        if plan.truncated:
            _set_flag(
                conn,
                plan.mint,
                "pool_list_truncated",
                f"stopped at the {len(plan.fetched)}-pool page cap; the pool count is a floor",
                now,
            )

    return result


def _mark_low_confidence(conn: sqlite3.Connection, mint: str, *, now: int) -> None:
    """Record that resolution has not succeeded (LOW = discovery data only, spec §4.2).

    ``NULL`` becomes ``LOW``; anything better is left alone, so a transient API error cannot
    undo a confirmed resolution.
    """
    with _tx(conn):
        conn.execute(
            "UPDATE token SET identity_confidence = 'LOW', updated_at = ?"
            " WHERE mint = ? AND identity_confidence IS NULL",
            (now, mint),
        )


# --------------------------------------------------------------------------- #
# work list and fetching
# --------------------------------------------------------------------------- #
def _resume_page(detail: str | None) -> int:
    """The page a resumed pool list starts at, from its ``pool_list_truncated`` flag detail."""
    if not detail or not detail.startswith(RESUME_PREFIX):
        return 1
    head = detail.split(";", 1)[0].strip()
    try:
        value = int(head.split("=", 1)[1])
    except (IndexError, ValueError):
        return 1
    return value if value >= 1 else 1


def _stored_next_page(conn: sqlite3.Connection, mint: str) -> int:
    """The page after the highest ``page_index`` stored for a mint (1 when there is none)."""
    row = conn.execute(
        "SELECT COALESCE(MAX(page_index), 0) AS last FROM pool WHERE mint = ?", (mint,)
    ).fetchone()
    last = int(row["last"] or 0) if row is not None else 0
    return last + 1 if last >= 1 else 1


def _record_page_progress(
    conn: sqlite3.Connection,
    mint: str,
    *,
    start_page: int,
    last_page: int,
    truncated: bool,
    now: int,
) -> None:
    """Keep, advance or close the resume flag after a mint's pool list was read.

    A truncated list is continued on a later run, page by page, so an incomplete mint can reach a
    complete history instead of staying a floor forever. The hard cap ends that: a token with
    hundreds of pools is not worth unbounded calls, and the published flag records the floor.
    """
    with _tx(conn):
        if truncated and last_page >= DEFAULT_PAGE_HARD_CAP:
            _set_flag(
                conn,
                mint,
                TRUNCATED_FLAG,
                f"read pages {start_page}-{last_page} (hard cap); the pool count is a floor",
                now,
            )
        elif truncated:
            _set_flag(
                conn,
                mint,
                TRUNCATED_FLAG,
                f"{RESUME_PREFIX}{last_page + 1}; read pages {start_page}-{last_page},"
                f" the pool count is a floor",
                now,
            )
        else:
            conn.execute(
                "DELETE FROM token_flag WHERE mint = ? AND flag = ?", (mint, TRUNCATED_FLAG)
            )
    _log(
        "page_progress",
        mint=mint,
        start_page=start_page,
        last_page=last_page,
        truncated=truncated,
    )


def select_work(conn: sqlite3.Connection, options: ResolveOptions) -> list[str]:
    """Mints to resolve: explicit ones, or every token that has unresolved pools."""
    if options.mints is not None:
        # Explicit requests are returned as given: a missing mint becomes ``not_observed`` and an
        # excluded one becomes ``no_eligible_pools``, both reported rather than silently dropped.
        return list(dict.fromkeys(options.mints))
    return [row["mint"] for row in conn.execute(WORK_SQL)]


def _fetch_pool_list(
    api: CoinGeckoOnchain,
    mint: str,
    *,
    max_pages: int,
    now: int,
    start_page: int = 1,
    hard_page_cap: int = DEFAULT_PAGE_HARD_CAP,
) -> tuple[list[PoolRecord], list[RejectedPool], int, bool, list[tuple[list, int]], int]:
    """Page ``tokens/{mint}/pools``, optionally continuing a list from an earlier run.

    Returns records, rejects, pages fetched, truncated, the raw bodies for the forward observation
    writer (each paired with the instant the body was fetched), and the last page number read.

    ``start_page`` > 1 resumes a list that a previous run cut at the page cap. The pages already
    read cost nothing while their ``http_cache`` row lasts (6 h), and the union of the fetched
    pages with the stored pool rows is still the complete history for canonical selection.
    """
    records: list[PoolRecord] = []
    rejects: list[RejectedPool] = []
    bodies: list[tuple[list, int]] = []
    seen_pages: set[frozenset[str]] = set()
    repeated = False
    pages = 0
    truncated = False
    last = min(hard_page_cap, max(start_page, 1) + max_pages - 1)
    last_page = max(start_page, 1) - 1
    for page_index in range(max(start_page, 1), last + 1):
        page = api.token_pools(mint, page_index)
        pages += 1
        last_page = page_index
        body = page.response.body if page.response is not None else {"data": page.items}
        page_records, page_rejects = parse_page(
            body, source="token_pools", page_index=page_index, now=now
        )
        fetched_at = int(page.response.fetched_at) if page.response is not None else now
        addresses = frozenset(
            [record.address for record in page_records]
            + [reject.address for reject in page_rejects]
        )
        if addresses and addresses in seen_pages:
            # P10: the endpoint returned a page it already returned in this run, so its pool
            # list has cycled. Paging on would spend calls up to the hard cap and find nothing.
            repeated = True
            break
        seen_pages.add(addresses)
        bodies.append((page.items, fetched_at))
        records.extend(page_records)
        rejects.extend(page_rejects)
        if len(page.items) < PAGE_SIZE:
            break
    else:
        # A full page at the bound: the list is a floor, not the whole history. The caller
        # decides, from ``last_page``, whether to resume later or to stop at the hard cap.
        truncated = True
    if repeated:
        truncated = False
        _log("pool_page_repeated", mint=mint, page=last_page)
    return records, rejects, pages, truncated, bodies, last_page


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def run_resolution(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    options: ResolveOptions | None = None,
    *,
    now: int | None = None,
    run_id: str | None = None,
) -> ResolveResult:
    """Resolve every selected mint. One transaction per mint; failures never corrupt another."""
    options = options or ResolveOptions()
    started = int(now if now is not None else time.time())
    run_id = claim_run_id(conn, run_id or make_run_id(started, options))
    if getattr(api.client, "run_id", run_id) != run_id:
        # Every ledger row must belong to the run that actually executes, including a re-entered
        # crashed run whose id was reclaimed.
        api.client.set_run_id(run_id)

    counters: dict = {
        "mints_considered": 0,
        "mints_resolved": 0,
        "mints_incomplete": 0,
        "mints_no_pools": 0,
        "mints_failed": 0,
        "mints_resumed": 0,
        "pools_fetched": 0,
        "pools_inserted": 0,
        "pools_updated": 0,
        "pools_rejected": 0,
        "pools_missing_created_at": 0,
        "canonical": 0,
        "sibling": 0,
        "expansion": 0,
        "canonical_changed": 0,
        "launch_ts_corrected": 0,
        "confidence": {"HIGH": 0, "MEDIUM": 0, "LOW": 0},
        "api_calls": 0,
        "cache_hits": 0,
        "budget_exhausted": False,
        "dry_run": options.dry_run,
        "outcomes": {},
        "flow_inserted": 0,
        "reserve_inserted": 0,
        "flow_skipped_no_pool": 0,
        "flow_failed": 0,
    }
    result = ResolveResult(
        run_id=run_id,
        outcome="failed",
        started_at=started,
        finished_at=started,
        dry_run=options.dry_run,
        counters=counters,
    )

    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome, counters)"
        " VALUES (?, 'resolve', ?, 'running', '{}')"
        " ON CONFLICT(run_id) DO UPDATE SET started_at = excluded.started_at,"
        " finished_at = NULL, outcome = 'running', counters = '{}', error = NULL",
        (run_id, started),
    )

    mints = select_work(conn, options)
    counters["mints_considered"] = len(mints)
    fatal: str | None = None
    stop = False

    for mint in mints:
        if stop:
            break
        state_row = conn.execute(
            "SELECT state FROM token WHERE mint = ?", (mint,)
        ).fetchone()
        if state_row is None:
            outcome = MintResult(mint=mint, status="not_observed", detail="mint is not in the database")
            result.mints.append(outcome)
            counters["mints_failed"] += 1
            counters["outcomes"][mint] = "not_observed"
            _log("mint_not_observed", mint=mint)
            continue
        if state_row["state"] == "EXCLUDED":
            outcome = MintResult(
                mint=mint,
                status="no_eligible_pools",
                detail="token is EXCLUDED (a discovery exclusion is not resolved into a launch)",
            )
            result.mints.append(outcome)
            counters["mints_no_pools"] += 1
            counters["outcomes"][mint] = "no_eligible_pools"
            _log("mint_excluded_skipped", mint=mint)
            continue

        resume = conn.execute(
            "SELECT detail FROM token_flag WHERE mint = ? AND flag = ?", (mint, TRUNCATED_FLAG)
        ).fetchone()
        resume_detail = resume["detail"] if resume is not None else None
        start_page = _resume_page(resume_detail)
        if start_page == 1 and resume_detail:
            # A pre-P8 flag says only that the list was a floor: continue after the last page the
            # stored pool rows came from, instead of re-reading the pages we already have.
            start_page = _stored_next_page(conn, mint)
        if start_page > 1:
            counters["mints_resumed"] += 1
        try:
            records, rejects, pages, truncated, bodies, last_page = _fetch_pool_list(
                api, mint, max_pages=options.max_pages, now=started, start_page=start_page
            )
        except BudgetExhausted as exc:
            counters["budget_exhausted"] = True
            counters["outcomes"][mint] = "budget_exhausted"
            result.mints.append(
                MintResult(mint=mint, status="budget_exhausted", detail=str(exc))
            )
            counters["mints_failed"] += 1
            if not options.dry_run:
                _mark_low_confidence(conn, mint, now=started)
            _log("budget_exhausted", mint=mint, detail=str(exc))
            stop = True
            continue
        except AuthError as exc:
            fatal = str(exc)
            counters["outcomes"][mint] = "api_failure"
            result.mints.append(MintResult(mint=mint, status="api_failure", detail=str(exc)))
            counters["mints_failed"] += 1
            _log("auth_failed", mint=mint, detail=str(exc))
            stop = True
            continue
        except SourceError as exc:
            counters["outcomes"][mint] = "api_failure"
            result.mints.append(MintResult(mint=mint, status="api_failure", detail=str(exc)))
            counters["mints_failed"] += 1
            if not options.dry_run:
                _mark_low_confidence(conn, mint, now=started)
            _log("api_failure", mint=mint, detail=str(exc))
            continue

        counters["pools_fetched"] += len(records) + len(rejects)
        counters["pools_rejected"] += len(rejects)
        counters["pools_missing_created_at"] += sum(
            1 for reject in rejects if _is_missing_timestamp(reject)
        )
        for reject in rejects:
            _log("pool_rejected", mint=mint, reason=reject.reason, address=reject.address,
                 page=reject.page_index)

        if not records and not rejects:
            outcome = MintResult(
                mint=mint, status="no_pools", detail="the token-pools endpoint returned no rows",
                pages=pages,
            )
            result.mints.append(outcome)
            counters["mints_no_pools"] += 1
            counters["outcomes"][mint] = "no_pools"
            if not options.dry_run:
                _mark_low_confidence(conn, mint, now=started)
            _log("no_pools", mint=mint, pages=pages)
            continue

        plan = plan_mint(
            conn, mint, records=records, rejects=rejects, truncated=truncated, pages=pages
        )

        if options.dry_run:
            outcome = MintResult(
                mint=mint,
                status=plan.status,
                detail=plan.detail,
                pools_fetched=len(plan.fetched),
                pools_valid=len(plan.fetched),
                pools_rejected=plan.rejected,
                pages=pages,
                truncated=plan.truncated,
                canonical_pool=plan.canonical.address if plan.canonical else None,
                launch_ts=plan.canonical.created_ts if plan.canonical else None,
                confidence=plan.confidence,
                siblings=plan.siblings,
                expansions=plan.expansions,
            )
            if plan.canonical is not None:
                token_row = conn.execute(
                    "SELECT launch_ts, canonical_pool FROM token WHERE mint = ?", (mint,)
                ).fetchone()
                outcome.canonical_changed = token_row["canonical_pool"] != plan.canonical.address
                outcome.launch_ts_corrected = plan.canonical.created_ts < int(token_row["launch_ts"])
            result.mints.append(outcome)
        else:
            try:
                outcome = _apply_plan(conn, plan, now=started)
                result.mints.append(outcome)
                # P2: the same bodies carry rolling flow and reserve values. Written after the
                # resolution transaction, in their own guarded transaction, so a collection
                # failure can never roll the pool rows back.
                for items, fetched_at in bodies:
                    record_observations(
                        conn,
                        items,
                        source="token_pools",
                        observed_ts=fetched_at,
                        retrieved_at=started,
                        counters=counters,
                    )
                # P8: a list cut at the page cap is continued on a later run, not abandoned.
                if outcome.resolved:
                    _record_page_progress(
                        conn,
                        mint,
                        start_page=start_page,
                        last_page=last_page,
                        truncated=plan.truncated,
                        now=started,
                    )
            except sqlite3.Error as exc:
                counters["outcomes"][mint] = "write_failed"
                result.mints.append(
                    MintResult(mint=mint, status="write_failed", detail=str(exc),
                               pages=pages, truncated=truncated)
                )
                counters["mints_failed"] += 1
                _log("write_failed", mint=mint, detail=str(exc))
                continue

        if outcome.resolved:
            counters["mints_resolved"] += 1
            counters["canonical"] += 1
            counters["sibling"] += outcome.siblings
            counters["expansion"] += outcome.expansions
            if outcome.status == "resolved_incomplete":
                counters["mints_incomplete"] += 1
        elif outcome.status in ("no_pools", "no_eligible_pools"):
            counters["mints_no_pools"] += 1
        else:
            counters["mints_failed"] += 1

        if outcome.confidence in counters["confidence"]:
            counters["confidence"][outcome.confidence] += 1
        if outcome.canonical_changed:
            counters["canonical_changed"] += 1
        if outcome.launch_ts_corrected:
            counters["launch_ts_corrected"] += 1
        if not options.dry_run:
            counters["pools_inserted"] += outcome.inserted
            counters["pools_updated"] += outcome.updated
        counters["outcomes"][mint] = outcome.status
        _log(
            "mint_resolved",
            mint=mint,
            status=outcome.status,
            canonical=outcome.canonical_pool,
            pools=outcome.pools_valid,
            siblings=outcome.siblings,
            expansions=outcome.expansions,
            confidence=outcome.confidence,
            truncated=outcome.truncated,
        )

    # A mint whose list was a floor is still a resolution, but the run is not "clean".
    counters["api_calls"], counters["cache_hits"] = ledger_counts(conn, run_id)

    finished = int(now if now is not None else time.time())
    outstanding = counters["mints_considered"] - counters["mints_resolved"]
    if counters["mints_resolved"] == 0 and counters["mints_failed"] > 0:
        outcome_name = "failed"
    elif outstanding or counters["mints_incomplete"] or counters["budget_exhausted"]:
        outcome_name = "partial"
    else:
        outcome_name = "ok"

    result.outcome = outcome_name
    result.finished_at = finished
    result.error = fatal

    conn.execute(
        "UPDATE ingest_run SET finished_at = ?, outcome = ?, counters = ?, error = ?"
        " WHERE run_id = ?",
        (finished, outcome_name, json.dumps(counters, sort_keys=True), fatal, run_id),
    )
    _log(
        "run_finished",
        run_id=run_id,
        outcome=outcome_name,
        resolved=counters["mints_resolved"],
        incomplete=counters["mints_incomplete"],
        failed=counters["mints_failed"],
        dry_run=options.dry_run,
    )
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.jobs.resolve",
        description="Rigzy M3 — resolve tokens to pools and choose the canonical launch pool.",
        epilog=(
            "exit codes: 0 every mint resolved with complete history, 3 partial (some mint "
            "failed, or its pool list hit the page cap so the count is a floor), 1 failed "
            "(no mint resolved, auth error or configuration error)"
        ),
    )
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument(
        "--mint",
        action="append",
        default=None,
        metavar="MINT",
        help="resolve only this mint (repeatable); default is every mint with unresolved pools",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"pages of tokens/{{mint}}/pools to read (default: {DEFAULT_MAX_PAGES} = 80 pools)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="fetch and plan without writing any row"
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

    try:
        options = ResolveOptions(
            mints=tuple(args.mint) if args.mint else None,
            max_pages=args.max_pages,
            dry_run=args.dry_run,
        )
    except (ValueError, InvalidIdentifier) as exc:
        print(f"resolve: {exc}", file=sys.stderr)
        return EXIT_FAILED

    started = int(time.time())
    run_id = args.run_id or make_run_id(started, options)
    path = Path(args.db) if args.db else db_path()

    conn = None
    client = None
    try:
        conn = init_db(path)
        client = CoinGeckoClient(ClientConfig.from_env(scheduled=True), conn, run_id=run_id)
        result = run_resolution(
            conn, CoinGeckoOnchain(client), options, now=started, run_id=run_id
        )
    except (MissingApiKey, SourceError) as exc:
        print(f"resolve: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except sqlite3.Error as exc:
        print(f"resolve: database error: {exc}", file=sys.stderr)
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
            json.dumps(result.to_report(), indent=2) + "\n", encoding="utf-8"
        )
        print(f"report written to {report_path}")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
