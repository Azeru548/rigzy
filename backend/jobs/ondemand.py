"""On-demand lookup: resolve a valid mint that discovery has never seen.

Discovery only surfaces fresh pools, so a mint that launched earlier — BONK is the worked
example — is absent from the database and the read API answers 404. This module closes that
gap without weakening any existing rule:

1. Fetch ``tokens/{mint}/pools`` pages through the existing client (budgets, rate limits and
   ledger untouched) until a pool that actually involves the mint is found. If none exists,
   nothing is inserted: ``launch_ts`` is ``NOT NULL`` and inventing one would fabricate a
   launch.
2. Seed a provisional ``DISCOVERED`` token row (symbol/name from the side-loaded token leg,
   ``launch_ts`` = earliest matching pool seen so far merely as a placeholder — resolution
   corrects it to the canonical pool's creation time via ``MIN``).
3. Hand over to the existing jobs unchanged: :func:`run_resolution` (canonical selection,
   confidence, truncation flags), :func:`run_observation` for this mint only (candles and
   metrics, with honest ``GAP``/``UNAVAILABLE`` statuses where coverage is absent) and
   :func:`run_cohorts` for this mint only.

No metric, pool relation or benchmark is invented here. A mint the provider does not know
returns ``no_pools``; a mint with pools but no orderable one returns ``no_eligible_pools``;
budget and rate-limit failures are reported as their own statuses so the caller can answer
429 instead of pretending the lookup happened.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field

from backend.jobs.cohort_snapshot import CohortOptions, run_cohorts
from backend.jobs.observe import ObserveOptions, run_observation
from backend.jobs.pool_records import PAGE_SIZE, parse_page
from backend.jobs.resolve import ResolveOptions, make_run_id, run_resolution
from backend.jobs.runlog import claim_run_id, tx as _tx
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.endpoints import validate_identifier
from backend.sources.errors import (
    AuthError,
    BudgetExhausted,
    RateLimited,
    RequestRejected,
    SourceError,
)

LOGGER = logging.getLogger("rigzy.ondemand")

#: Pages read while seeding. Only the first page that involves the mint is needed to seed;
#: the full bounded read happens in resolution, where caching (6 h TTL) makes the overlap
#: free. The cap exists so a mint whose pools never involve it cannot page forever.
SEED_MAX_PAGES = 4


def _log(event: str, **fields: object) -> None:
    LOGGER.info(json.dumps({"event": event, **fields}, sort_keys=True, default=str))


@dataclass
class OnDemandResult:
    mint: str
    status: str  # resolved | resolved_incomplete | no_pools | no_eligible_pools |
    #              api_failure | budget_exhausted | rate_limited | auth_failed
    detail: str | None = None
    canonical_pool: str | None = None
    launch_ts: int | None = None
    identity_confidence: str | None = None
    pools: int = 0
    pages: int = 0
    truncated: bool = False
    provider_calls: int = 0  # network calls consumed (cache_hit = 0 ledger rows)
    cache_hits: int = 0
    metrics: dict[str, str] = field(default_factory=dict)
    observed: bool = False  # a token row exists after the lookup

    def as_dict(self) -> dict:
        return {
            "mint": self.mint,
            "status": self.status,
            "detail": self.detail,
            "canonical_pool": self.canonical_pool,
            "launch_ts": self.launch_ts,
            "identity_confidence": self.identity_confidence,
            "pools": self.pools,
            "pages": self.pages,
            "truncated": self.truncated,
            "provider_calls": self.provider_calls,
            "cache_hits": self.cache_hits,
            "metrics": self.metrics,
            "observed": self.observed,
        }


def _ledger_totals(conn: sqlite3.Connection) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(cache_hit = 0), 0) AS calls,"
        " COALESCE(SUM(cache_hit = 1), 0) AS hits FROM api_request"
    ).fetchone()
    return int(row["calls"]), int(row["hits"])


def _finalize_run(
    conn: sqlite3.Connection, run_id: str, *, outcome: str, counters: dict, error: str | None,
    now: int,
) -> None:
    conn.execute(
        "UPDATE ingest_run SET finished_at = ?, outcome = ?, counters = ?, error = ?"
        " WHERE run_id = ?",
        (now, outcome, json.dumps(counters, sort_keys=True), error, run_id),
    )


def _seed_token(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    mint: str,
    *,
    now: int,
    max_pages: int = SEED_MAX_PAGES,
) -> tuple[bool, str | None, int, int]:
    """Insert a provisional token row from the first pools that involve ``mint``.

    Returns ``(seeded, detail, pages_read, matching_pools)``. ``seeded`` is False when the
    provider returned no pool involving the mint; the caller then reports ``no_pools`` (or
    ``no_eligible_pools`` when rows came back but none was usable) and writes nothing.

    Provider exceptions propagate: the caller maps them to honest statuses.
    """
    symbol: str | None = None
    name: str | None = None
    earliest: int | None = None
    matching = 0
    saw_rejects = 0
    pages = 0
    for page_index in range(1, max_pages + 1):
        page = api.token_pools(mint, page_index)
        pages += 1
        body = page.response.body if page.response is not None else {"data": page.items}
        records, rejects = parse_page(body, source="token_pools", page_index=page_index, now=now)
        saw_rejects += len(rejects)
        for record in records:
            if record.base_mint == mint:
                symbol = symbol or record.base_symbol
                name = name or record.base_name
            elif record.quote_mint == mint:
                symbol = symbol or record.quote_symbol
                name = name or record.quote_name
            else:
                continue
            matching += 1
            earliest = record.created_ts if earliest is None else min(earliest, record.created_ts)
        if matching:
            break
        if len(page.items) < PAGE_SIZE:
            break

    if earliest is None:
        detail = (
            "pool rows came back but none was usable (rejected)"
            if saw_rejects
            else "the token-pools endpoint returned no pools for this mint"
        )
        return False, detail, pages, 0

    with _tx(conn):
        conn.execute(
            "INSERT INTO token (mint, symbol, name, launch_ts, launch_day, state,"
            " created_at, updated_at) VALUES (?,?,?,?, strftime('%Y-%m-%d', ?, 'unixepoch'),"
            " 'DISCOVERED', ?, ?)"
            " ON CONFLICT(mint) DO UPDATE SET"
            "   symbol = COALESCE(token.symbol, excluded.symbol),"
            "   name = COALESCE(token.name, excluded.name),"
            "   launch_ts = MIN(token.launch_ts, excluded.launch_ts),"
            "   launch_day = strftime('%Y-%m-%d', MIN(token.launch_ts, excluded.launch_ts),"
            "     'unixepoch'),"
            "   updated_at = excluded.updated_at",
            (mint, symbol, name, earliest, earliest, now, now),
        )
    _log("token_seeded", mint=mint, pages=pages, matching=matching, launch_ts=earliest)
    return True, None, pages, matching


def run_on_demand(
    conn: sqlite3.Connection,
    api: CoinGeckoOnchain,
    mint: str,
    *,
    now: int | None = None,
) -> OnDemandResult:
    """Resolve, observe and snapshot one mint, creating its rows if they do not exist.

    Idempotent: re-running for an already-resolved mint reuses the stored resolution,
    re-observes (closed candles are immutable, so this is a refresh) and rewrites the
    current hour's cohort snapshot. Provider failures become statuses, never exceptions,
    except database errors which propagate.
    """
    validate_identifier(mint, "mint")
    started = int(now if now is not None else time.time())
    calls_before, hits_before = _ledger_totals(conn)

    def finish(result: OnDemandResult) -> OnDemandResult:
        calls_after, hits_after = _ledger_totals(conn)
        result.provider_calls = calls_after - calls_before
        result.cache_hits = hits_after - hits_before
        row = conn.execute(
            "SELECT canonical_pool, launch_ts, identity_confidence FROM token WHERE mint = ?",
            (mint,),
        ).fetchone()
        if row is not None:
            result.observed = True
            result.canonical_pool = result.canonical_pool or row["canonical_pool"]
            result.launch_ts = result.launch_ts or int(row["launch_ts"])
            result.identity_confidence = (
                result.identity_confidence or row["identity_confidence"]
            )
        _log("on_demand_finished", mint=mint, status=result.status,
             provider_calls=result.provider_calls, cache_hits=result.cache_hits)
        return result

    existing = conn.execute(
        "SELECT state, canonical_pool FROM token WHERE mint = ?", (mint,)
    ).fetchone()
    if existing is not None and existing["state"] == "EXCLUDED":
        return finish(OnDemandResult(
            mint=mint, status="no_eligible_pools",
            detail="token is EXCLUDED (a discovery exclusion is not resolved into a launch)",
        ))

    # One resolve run row covers the seed fetches too, so every ledger row written by the
    # seed points at a real ingest_run (the FK requires it) and resolution reclaims the
    # same id instead of starting a second run.
    resolve_run_id = claim_run_id(conn, make_run_id(started, ResolveOptions(mints=(mint,))))
    api.client.set_run_id(resolve_run_id)
    conn.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome, counters)"
        " VALUES (?, 'resolve', ?, 'running', '{}')"
        " ON CONFLICT(run_id) DO UPDATE SET started_at = excluded.started_at,"
        " finished_at = NULL, outcome = 'running', counters = '{}', error = NULL",
        (resolve_run_id, started),
    )

    def fail(status: str, detail: str) -> OnDemandResult:
        _finalize_run(conn, resolve_run_id, outcome="failed",
                      counters={"on_demand": True, "status": status}, error=detail, now=started)
        return finish(OnDemandResult(mint=mint, status=status, detail=detail))

    needs_resolution = existing is None or not existing["canonical_pool"]
    if needs_resolution:
        try:
            seeded, detail, _pages, _matching = _seed_token(conn, api, mint, now=started)
        except BudgetExhausted as exc:
            return fail("budget_exhausted", str(exc))
        except RateLimited as exc:
            return fail("rate_limited", str(exc))
        except AuthError as exc:
            return fail("auth_failed", str(exc))
        except RequestRejected as exc:
            if exc.status == 404:
                _finalize_run(conn, resolve_run_id, outcome="partial",
                              counters={"on_demand": True, "status": "no_pools"},
                              error=None, now=started)
                return finish(OnDemandResult(
                    mint=mint, status="no_pools",
                    detail="the provider returned no pools for this mint (HTTP 404)",
                ))
            return fail("api_failure", str(exc))
        except SourceError as exc:
            return fail("api_failure", str(exc))
        if not seeded:
            status = (
                "no_pools"
                if detail and "returned no pools" in detail
                else "no_eligible_pools"
            )
            _finalize_run(conn, resolve_run_id, outcome="partial",
                          counters={"on_demand": True, "status": status},
                          error=None, now=started)
            return finish(OnDemandResult(mint=mint, status=status, detail=detail))

    status = "resolved"
    detail = "token was already resolved; observation refreshed" if not needs_resolution else None
    pools = pages = 0
    truncated = False
    if needs_resolution:
        resolution = run_resolution(
            conn, api, ResolveOptions(mints=(mint,)), now=started, run_id=resolve_run_id
        )
        mint_result = resolution.mints[0] if resolution.mints else None
        if mint_result is None:  # pragma: no cover - select_work always returns the mint
            return fail("api_failure", "resolution produced no result for this mint")
        status = mint_result.status
        detail = mint_result.detail or detail
        pools, pages, truncated = mint_result.pools_valid, mint_result.pages, mint_result.truncated
        if status == "budget_exhausted":
            return finish(OnDemandResult(mint=mint, status=status, detail=detail,
                                         pools=pools, pages=pages, truncated=truncated))
        if status == "api_failure":
            return finish(OnDemandResult(mint=mint, status=status, detail=detail,
                                         pools=pools, pages=pages, truncated=truncated))
        if status not in ("resolved", "resolved_incomplete"):
            return finish(OnDemandResult(mint=mint, status=status, detail=detail,
                                         pools=pools, pages=pages, truncated=truncated))

    # Candles and metrics for this mint only. The explicit-mint path in observe bypasses the
    # recency filter, which is exactly what an old launch (BONK) needs; anything the provider
    # does not hold for the launch window comes back as GAP/UNAVAILABLE metric statuses.
    observation = run_observation(conn, api, ObserveOptions(mints=(mint,)), now=started)
    metrics: dict[str, str] = {}
    if observation.tokens:
        metrics = dict(observation.tokens[0].metrics)

    # Cohort comparison for this mint only; ineligible or immature tokens are skipped by
    # the job and stay honestly unbenchmarked.
    run_cohorts(conn, CohortOptions(mints=(mint,)), now=started)

    result = OnDemandResult(
        mint=mint, status=status, detail=detail, pools=pools, pages=pages,
        truncated=truncated, metrics=metrics,
    )
    return finish(result)
