"""M3 resolution tests: canonical selection, pagination, failure vocabulary, rollback.

Real client (throttle, retries, ledger, cache), real migrated SQLite, mocked transport only.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from backend.db.invariants import check_invariants
from backend.jobs import resolve as resolve_job
from backend.jobs.canonical import (
    PoolCandidate,
    classify_relations,
    relation_for,
    select_canonical,
)
from backend.jobs.resolve import (
    EXIT_FAILED,
    EXIT_PARTIAL,
    ResolveOptions,
    run_resolution,
    select_work,
)
from backend.sources.coingecko import CoinGeckoOnchain
from backend.tests.helpers import MINT, MINT_B, POOL, POOL_B, TEST_API_KEY, add_pool, add_token
from backend.tests.httping import FakeClock, json_response, make_client

NOW = int(datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc).timestamp())
SOL = "So11111111111111111111111111111111111111112"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
HOUR = 3600

#: 2026-12-08 09:00:00Z — the launch instant most tests build around.
T0800 = int(datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc).timestamp())
T1000 = int(datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc).timestamp())
T1200 = int(datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc).timestamp())


def addr(tag: str) -> str:
    digest = hashlib.sha256(tag.encode("utf-8")).hexdigest() * 2
    return "".join(BASE58[int(digest[i : i + 2], 16) % 58] for i in range(0, 88, 2))


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# token-pools payloads
# --------------------------------------------------------------------------- #
def tp_item(
    address: str,
    *,
    created_ts: int | None = T1000,
    volume: str | None = "0",
    mint: str = MINT,
    quote: str = SOL,
    dex: str | None = "pumpswap",
    reserve: str | None = "1000",
    base_symbol: str | None = "TEST",
) -> dict:
    attributes: dict = {"address": address, "name": "TEST / SOL"}
    if created_ts is not None:
        attributes["pool_created_at"] = iso(created_ts)
    if volume is not None:
        attributes["volume_usd"] = {"m5": "0", "h1": "0", "h6": "0", "h24": volume}
    if reserve is not None:
        attributes["reserve_in_usd"] = reserve
    item: dict = {
        "id": f"solana_{address}",
        "type": "pool",
        "attributes": attributes,
        "relationships": {
            "base_token": {"data": {"id": f"solana_{mint}", "type": "token"}},
            "quote_token": {"data": {"id": f"solana_{quote}", "type": "token"}},
        },
    }
    if dex is not None:
        item["relationships"]["dex"] = {"data": {"id": dex, "type": "dex"}}
    item["_symbols"] = {mint: (base_symbol, "Test Token"), quote: ("SOL", "Wrapped SOL")}
    return item


def tp_body(items: list[dict], *, with_included: bool = True) -> dict:
    body: dict = {
        "data": [{k: v for k, v in item.items() if k != "_symbols"} for item in items],
        "meta": {},
    }
    if with_included:
        included: list[dict] = []
        seen: set[str] = set()
        for item in items:
            for mint, (symbol, name) in (item.get("_symbols") or {}).items():
                if mint in seen or symbol is None:
                    continue
                seen.add(mint)
                included.append(
                    {
                        "id": f"solana_{mint}",
                        "type": "token",
                        "attributes": {"address": mint, "symbol": symbol, "name": name},
                    }
                )
        body["included"] = included
    return body


def _mint_of(path: str) -> str:
    marker = "/tokens/"
    assert marker in path, path
    return path.split(marker, 1)[1].split("/", 1)[0]


def make_handler(pages: dict, calls: list | None = None):
    """Serve ``{(mint, page): body | Exception | Response}``; missing pages are empty."""

    def handler(request: httpx.Request) -> httpx.Response:
        mint = _mint_of(request.url.path)
        page = int(request.url.params.get("page", "1"))
        if calls is not None:
            calls.append((mint, page))
        value = pages.get((mint, page))
        if value is None:
            return json_response({"data": [], "meta": {}})
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return json_response(value)

    return handler


def resolve(
    conn: sqlite3.Connection,
    pages: dict,
    *,
    mints: tuple[str, ...] | None = (MINT,),
    max_pages: int = 4,
    dry_run: bool = False,
    run_id: str = "resolve-test",
    clock: FakeClock | None = None,
    calls: list | None = None,
    **client_overrides,
):
    clock = clock or FakeClock(NOW)
    client = make_client(
        conn, make_handler(pages, calls), clock=clock, run_id=run_id, **client_overrides
    )
    try:
        api = CoinGeckoOnchain(client)
        options = ResolveOptions(mints=mints, max_pages=max_pages, dry_run=dry_run)
        return run_resolution(conn, api, options, now=NOW, run_id=run_id)
    finally:
        client.close()


def rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


def seed_token(conn: sqlite3.Connection, *, state: str = "DISCOVERED", confidence=None,
               launch_ts: int = T1000, canonical: str | None = None, mint: str = MINT) -> str:
    add_token(conn, mint, launch_ts=launch_ts, state=state, confidence=confidence,
              canonical_pool=canonical)
    return mint


def seed_pool(conn: sqlite3.Connection, address: str, *, mint: str = MINT,
              created_ts: int = T1000, relation: str = "unknown") -> str:
    return add_pool(conn, address, mint=mint, created_ts=created_ts, relation=relation)


# --------------------------------------------------------------------------- #
# canonical selection unit tests
# --------------------------------------------------------------------------- #
def test_select_canonical_earliest_wins():
    pools = [
        PoolCandidate(addr("late"), T1200, 99999.0),
        PoolCandidate(addr("early"), T0800, 1.0),
    ]
    assert select_canonical(pools).address == addr("early")


def test_select_canonical_volume_breaks_a_timestamp_tie():
    quiet, busy = addr("quiet"), addr("busy")
    pools = [PoolCandidate(quiet, T1000, 10.0), PoolCandidate(busy, T1000, 5000.0)]
    assert select_canonical(pools).address == busy


def test_select_canonical_address_breaks_a_full_tie():
    a, b = sorted([addr("aaa"), addr("bbb")])
    pools = [PoolCandidate(b, T1000, 5.0), PoolCandidate(a, T1000, 5.0)]
    assert select_canonical(pools).address == a


def test_select_canonical_ignores_pools_without_a_timestamp():
    pools = [PoolCandidate(addr("undated"), None, 1e9), PoolCandidate(addr("dated"), T1000, 0.0)]
    assert select_canonical(pools).address == addr("dated")
    assert select_canonical([PoolCandidate(addr("only-undated"), None)]) is None


def test_unknown_volume_ranks_below_a_measured_zero():
    pools = [PoolCandidate(addr("unknown"), T1000, None), PoolCandidate(addr("zero"), T1000, 0.0)]
    assert select_canonical(pools).address == addr("zero")
    reversed_order = [PoolCandidate(addr("zero"), T1000, 0.0), PoolCandidate(addr("unknown"), T1000, None)]
    assert select_canonical(reversed_order).address == addr("zero")


def test_relation_boundaries():
    assert relation_for(T1000, T1000) == "expansion"  # same instant is not a sibling
    assert relation_for(T1000 + 1, T1000) == "sibling"
    assert relation_for(T1000 + 24 * HOUR, T1000) == "sibling"
    assert relation_for(T1000 + 24 * HOUR + 1, T1000) == "expansion"


def test_classify_relations_marks_only_the_selected_pool_canonical():
    canonical = PoolCandidate(addr("a"), T1000, 1.0)
    twin = PoolCandidate(addr("b"), T1000, 2.0)
    relations = classify_relations([canonical, twin], canonical)
    assert relations[addr("a")] == "canonical"
    assert relations[addr("b")] == "expansion"


# --------------------------------------------------------------------------- #
# multiple pools, siblings, expansions
# --------------------------------------------------------------------------- #
def test_multiple_pools_produce_canonical_sibling_and_expansion(db):
    launch, sibling, expansion = addr("launch"), addr("sibling"), addr("expansion")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body([
        tp_item(launch, created_ts=T1000),
        tp_item(sibling, created_ts=T1000 + 6 * HOUR),
        tp_item(expansion, created_ts=T1000 + 2 * 86400),
    ])}

    result = resolve(db, pages)

    assert result.outcome == "ok"
    relations = {r["address"]: r["relation"] for r in rows(db, "SELECT address, relation FROM pool")}
    assert relations[launch] == "canonical"
    assert relations[sibling] == "sibling"
    assert relations[expansion] == "expansion"
    token = rows(db, "SELECT canonical_pool, launch_ts, state, identity_confidence FROM token")[0]
    assert token["canonical_pool"] == launch
    assert token["launch_ts"] == T1000
    assert token["state"] == "RESOLVED"
    assert token["identity_confidence"] == "HIGH"
    assert result.counters["sibling"] == 1
    assert result.counters["expansion"] == 1
    assert result.counters["canonical"] == 1


def test_canonical_is_not_the_first_pool_in_the_response(db):
    first, earliest = addr("listed-first"), addr("actually-earliest")
    seed_token(db)
    seed_pool(db, first, created_ts=T1200)
    pages = {(MINT, 1): tp_body([
        tp_item(first, created_ts=T1200),
        tp_item(earliest, created_ts=T0800),
    ])}

    result = resolve(db, pages)

    token = rows(db, "SELECT canonical_pool, launch_ts FROM token")[0]
    assert token["canonical_pool"] == earliest
    assert token["launch_ts"] == T0800
    assert result.mints[0].canonical_changed is True


def test_sibling_includes_exactly_twenty_four_hours(db):
    launch = addr("l")
    at_boundary = addr("at-24h")
    past_boundary = addr("past-24h")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body([
        tp_item(launch, created_ts=T1000),
        tp_item(at_boundary, created_ts=T1000 + 24 * HOUR),
        tp_item(past_boundary, created_ts=T1000 + 24 * HOUR + 1),
    ])}

    resolve(db, pages)

    relations = {r["address"]: r["relation"] for r in rows(db, "SELECT address, relation FROM pool")}
    assert relations[at_boundary] == "sibling"
    assert relations[past_boundary] == "expansion"


# --------------------------------------------------------------------------- #
# pagination
# --------------------------------------------------------------------------- #
def test_pagination_reads_a_second_page(db):
    seed_token(db)
    page1 = [tp_item(addr(f"p1-{i}"), created_ts=T1200 + i) for i in range(20)]
    earliest = addr("p2-earliest")
    page2 = [tp_item(earliest, created_ts=T0800)]
    pages = {(MINT, 1): tp_body(page1), (MINT, 2): tp_body(page2)}
    calls: list = []

    result = resolve(db, pages, calls=calls)

    assert [c[1] for c in calls] == [1, 2]
    assert result.mints[0].pages == 2
    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == earliest
    assert result.counters["pools_fetched"] == 21


def test_more_than_twenty_pools_are_all_stored(db):
    seed_token(db)
    pages = {}
    all_items = []
    for page in (1, 2):
        items = [tp_item(addr(f"pg{page}-{i}"), created_ts=T1200 + page * 100 + i)
                 for i in range(20)]
        pages[(MINT, page)] = tp_body(items)
        all_items.extend(items)
    pages[(MINT, 3)] = tp_body([tp_item(addr("pg3-0"), created_ts=T0800)])

    result = resolve(db, pages)

    assert result.mints[0].pages == 3
    assert len(rows(db, "SELECT address FROM pool")) == 41
    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == addr("pg3-0")
    assert result.counters["confidence"]["HIGH"] == 1


# --------------------------------------------------------------------------- #
# tie-breaking through the job
# --------------------------------------------------------------------------- #
def test_volume_breaks_a_timestamp_tie_in_the_database(db):
    quiet, busy = addr("quiet"), addr("busy")
    seed_token(db)
    seed_pool(db, quiet, created_ts=T1000)
    pages = {(MINT, 1): tp_body([
        tp_item(quiet, created_ts=T1000, volume="10"),
        tp_item(busy, created_ts=T1000, volume="5000"),
    ])}

    resolve(db, pages)

    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == busy


def test_address_breaks_a_full_tie_in_the_database(db):
    a, b = sorted([addr("tie-a"), addr("tie-b")])
    seed_token(db)
    pages = {(MINT, 1): tp_body([
        tp_item(b, created_ts=T1000, volume="10"),
        tp_item(a, created_ts=T1000, volume="10"),
    ])}

    resolve(db, pages)

    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == a


# --------------------------------------------------------------------------- #
# earlier history found later
# --------------------------------------------------------------------------- #
def test_earlier_pool_found_after_initial_ingestion_corrects_the_token(db):
    known, later = addr("known"), addr("later")
    older = addr("older")
    seed_token(db, state="RESOLVED", confidence="HIGH", launch_ts=T1000, canonical=known)
    seed_pool(db, known, created_ts=T1000, relation="canonical")
    seed_pool(db, later, created_ts=T1200, relation="unknown")
    pages = {(MINT, 1): tp_body([tp_item(older, created_ts=T0800)])}

    result = resolve(db, pages)

    token = rows(db, "SELECT canonical_pool, launch_ts, state FROM token")[0]
    assert token["canonical_pool"] == older
    assert token["launch_ts"] == T0800
    assert token["state"] == "RESOLVED"
    relations = {r["address"]: r["relation"] for r in rows(db, "SELECT address, relation FROM pool")}
    assert relations[older] == "canonical"
    assert relations[known] == "sibling"  # +2h
    assert relations[later] == "sibling"  # +4h
    assert result.counters["launch_ts_corrected"] == 1
    assert result.counters["canonical_changed"] == 1


def test_stored_pool_absent_from_the_endpoint_can_still_be_canonical(db):
    stored_older = addr("stored-older")
    listed = addr("listed")
    seed_token(db)
    seed_pool(db, stored_older, created_ts=T0800)
    seed_pool(db, listed, created_ts=T1200)
    pages = {(MINT, 1): tp_body([tp_item(listed, created_ts=T1200)])}

    resolve(db, pages)

    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == stored_older
    assert rows(
        db, "SELECT relation FROM pool WHERE address = ?", (stored_older,)
    )[0]["relation"] == "canonical"


# --------------------------------------------------------------------------- #
# incomplete history
# --------------------------------------------------------------------------- #
def test_page_cap_marks_history_incomplete_and_caps_confidence(db):
    seed_token(db)
    pages = {}
    for page in (1, 2, 3, 4):
        pages[(MINT, page)] = tp_body(
            [tp_item(addr(f"cap{page}-{i}"), created_ts=T1200 + page * 100 + i) for i in range(20)]
        )
    calls: list = []

    result = resolve(db, pages, max_pages=4, calls=calls)

    assert len(calls) == 4  # hard stop at the observed 80-pool floor
    outcome = result.mints[0]
    assert outcome.truncated is True
    assert outcome.status == "resolved_incomplete"
    assert outcome.confidence == "MEDIUM"  # canonical is on page 1
    assert result.outcome == "partial"
    assert result.exit_code == EXIT_PARTIAL
    flag = rows(db, "SELECT detail FROM token_flag WHERE flag = 'pool_list_truncated'")
    assert flag and "floor" in flag[0]["detail"]
    assert result.counters["mints_incomplete"] == 1


def test_truncated_history_with_canonical_off_page_one_is_low_confidence(db):
    seed_token(db)
    pages = {}
    for page in (1, 2):
        pages[(MINT, page)] = tp_body(
            [tp_item(addr(f"f{page}-{i}"), created_ts=T1200 + page * 100 + i) for i in range(20)]
        )
    # A stored pool older than everything on page 1: the true launch may be outside the window.
    seed_pool(db, addr("stored-elder"), created_ts=T0800)

    result = resolve(db, pages, max_pages=2)

    assert result.mints[0].confidence == "LOW"
    assert result.mints[0].status == "resolved_incomplete"


def test_missing_creation_timestamp_is_reported_and_not_used(db):
    seed_token(db)
    undated, dated = addr("undated"), addr("dated")
    pages = {(MINT, 1): tp_body([
        tp_item(undated, created_ts=None),
        tp_item(dated, created_ts=T1000),
    ])}

    result = resolve(db, pages)

    outcome = result.mints[0]
    assert outcome.status == "resolved_incomplete"
    assert outcome.confidence == "LOW"
    assert result.counters["pools_missing_created_at"] == 1
    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] == dated
    assert rows(db, "SELECT address FROM pool WHERE address = ?", (undated,)) == []


def test_no_pools_returned_keeps_the_token_unresolved(db):
    seed_token(db)

    result = resolve(db, {(MINT, 1): tp_body([])})

    outcome = result.mints[0]
    assert outcome.status == "no_pools"
    assert outcome.canonical_pool is None
    token = rows(db, "SELECT state, canonical_pool, identity_confidence FROM token")[0]
    assert token["state"] == "DISCOVERED"
    assert token["canonical_pool"] is None
    assert token["identity_confidence"] == "LOW"
    assert result.outcome == "partial"


def test_all_pools_without_timestamps_is_no_eligible_pools(db):
    seed_token(db)
    pages = {(MINT, 1): tp_body([tp_item(addr("u1"), created_ts=None),
                                 tp_item(addr("u2"), created_ts=None)])}

    result = resolve(db, pages)

    assert result.mints[0].status == "no_eligible_pools"
    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] is None
    assert result.counters["pools_missing_created_at"] == 2


# --------------------------------------------------------------------------- #
# failures
# --------------------------------------------------------------------------- #
def test_api_failure_is_reported_without_writing_a_canonical_pool(db):
    seed_token(db)
    pages = {(MINT, 1): json_response({"error": "boom"}, status=500)}

    result = resolve(db, pages)

    outcome = result.mints[0]
    assert outcome.status == "api_failure"
    assert outcome.canonical_pool is None
    assert result.outcome == "failed"
    assert result.exit_code == EXIT_FAILED
    token = rows(db, "SELECT canonical_pool, state, identity_confidence FROM token")[0]
    assert token["canonical_pool"] is None
    assert token["state"] == "DISCOVERED"
    assert token["identity_confidence"] == "LOW"


def test_api_failure_does_not_downgrade_a_confirmed_resolution(db):
    launch = addr("kept")
    seed_token(db, state="OBSERVING", confidence="HIGH", launch_ts=T1000, canonical=launch)
    seed_pool(db, launch, created_ts=T1000, relation="canonical")
    db.execute("UPDATE pool SET relation = 'unknown' WHERE address = ?", (launch,))

    result = resolve(db, {(MINT, 1): json_response({"error": "boom"}, status=500)})

    assert result.mints[0].status == "api_failure"
    token = rows(db, "SELECT canonical_pool, state, identity_confidence FROM token")[0]
    assert token["identity_confidence"] == "HIGH"
    assert token["state"] == "OBSERVING"
    assert token["canonical_pool"] == launch


def test_budget_exhaustion_stops_the_run(db):
    other = MINT_B
    seed_token(db)
    seed_pool(db, POOL, created_ts=T1000)
    seed_token(db, mint=other)
    seed_pool(db, POOL_B, mint=other, created_ts=T1000)
    pages = {
        (MINT, 1): tp_body([tp_item(addr("a-1"), created_ts=T1000)]),
        (other, 1): tp_body([tp_item(addr("b-1"), created_ts=T1000, mint=other)]),
    }

    result = resolve(db, pages, mints=(MINT, other), hour_cap=1)

    statuses = {m.mint: m.status for m in result.mints}
    assert statuses[MINT] == "resolved"
    assert statuses[other] == "budget_exhausted"
    assert result.counters["budget_exhausted"] is True
    assert result.outcome == "partial"


def test_explicit_unknown_mint_is_reported(db):
    missing = addr("never-seen")

    result = resolve(db, {}, mints=(missing,), run_id="resolve-missing")

    assert len(result.mints) == 1
    assert result.mints[0].status == "not_observed"
    assert result.outcome == "failed"
    assert result.exit_code == EXIT_FAILED


def test_excluded_pool_is_never_promoted(db):
    anchor, fresh = addr("excluded"), addr("fresh")
    seed_token(db)
    seed_pool(db, anchor, created_ts=T0800, relation="excluded")
    pages = {(MINT, 1): tp_body([tp_item(fresh, created_ts=T1000)])}

    result = resolve(db, pages)

    relations = {r["address"]: r["relation"] for r in rows(db, "SELECT address, relation FROM pool")}
    assert relations[anchor] == "excluded"
    assert relations[fresh] == "canonical"
    assert result.mints[0].canonical_pool == fresh


def test_token_owned_by_another_mint_is_not_reassigned(db):
    conflict = addr("conflict")
    seed_token(db, mint=MINT_B)
    seed_pool(db, conflict, mint=MINT_B, created_ts=T0800)
    seed_token(db)
    pages = {(MINT, 1): tp_body([tp_item(conflict, created_ts=T0800),
                                 tp_item(addr("own"), created_ts=T1000)])}

    result = resolve(db, pages)

    assert rows(db, "SELECT mint FROM pool WHERE address = ?", (conflict,))[0]["mint"] == MINT_B
    assert result.mints[0].canonical_pool == addr("own")


# --------------------------------------------------------------------------- #
# transactions, idempotency, invariants
# --------------------------------------------------------------------------- #
def test_write_failure_rolls_the_whole_mint_back(db, monkeypatch):
    launch = addr("rollback")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body(
        [tp_item(addr(f"rb-{i}"), created_ts=T1200 + i) for i in range(19)]
        + [tp_item(launch, created_ts=T1000)]
    )}

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("simulated flag write failure")

    monkeypatch.setattr(resolve_job, "_set_flag", boom)
    result = resolve(db, pages, max_pages=1)  # a full single page => truncated => flag write

    assert result.mints[0].status == "write_failed"
    token = rows(db, "SELECT canonical_pool, state, identity_confidence FROM token")[0]
    assert token["canonical_pool"] is None
    assert token["state"] == "DISCOVERED"
    assert token["identity_confidence"] is None
    assert rows(db, "SELECT relation FROM pool WHERE address = ?", (launch,))[0]["relation"] == "unknown"
    assert len(rows(db, "SELECT address FROM pool")) == 1


def test_repeated_resolution_is_idempotent(db):
    launch, sibling = addr("i-launch"), addr("i-sibling")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body([
        tp_item(launch, created_ts=T1000),
        tp_item(sibling, created_ts=T1000 + HOUR),
    ])}
    clock = FakeClock(NOW)

    first = resolve(db, pages, run_id="run-1", clock=clock)
    snapshot = {
        "token": tuple(rows(db, "SELECT canonical_pool, launch_ts, state, identity_confidence FROM token")[0]),
        "pools": [tuple(r) for r in rows(db, "SELECT address, relation, category FROM pool ORDER BY address")],
    }
    second = resolve(db, pages, run_id="run-2", clock=clock)

    assert first.outcome == second.outcome == "ok"
    assert snapshot["token"] == tuple(
        rows(db, "SELECT canonical_pool, launch_ts, state, identity_confidence FROM token")[0]
    )
    assert snapshot["pools"] == [
        tuple(r) for r in rows(db, "SELECT address, relation, category FROM pool ORDER BY address")
    ]
    assert len(rows(db, "SELECT address FROM pool")) == 2
    assert second.counters["api_calls"] == 0  # token_pools is cached for 6h
    assert second.counters["cache_hits"] == 1


def test_a_truncated_pool_list_is_resumed_on_the_next_run(db):
    """P8: a list cut at the page cap is continued, not abandoned as a permanent floor."""
    from backend.jobs.pool_records import PAGE_SIZE

    seed_token(db)
    seed_pool(db, addr("resume-launch"), created_ts=T1000)
    pages = {}
    for page in (1, 2, 3, 4):
        pages[(MINT, page)] = tp_body(
            [tp_item(addr(f"p{page}-{i}"), created_ts=T1000 + i) for i in range(PAGE_SIZE)]
        )
    pages[(MINT, 5)] = tp_body(
        [tp_item(addr(f"p5-{i}"), created_ts=T1000 + 100 + i) for i in range(3)]
    )

    first = resolve(db, pages, run_id="resume-1")

    assert first.counters["mints_incomplete"] == 1
    flag = rows(
        db,
        "SELECT detail FROM token_flag WHERE mint = ? AND flag = 'pool_list_truncated'",
        (MINT,),
    )
    assert flag[0]["detail"].startswith("next_page=5")

    second = resolve(db, pages, run_id="resume-2")

    assert second.counters["mints_resumed"] == 1
    assert second.counters["api_calls"] == 1  # only page 5 is requested
    assert second.outcome == "ok"
    assert second.mints[0].status == "resolved"
    assert rows(db, "SELECT * FROM token_flag WHERE flag = 'pool_list_truncated'") == []


def test_a_repeated_page_ends_the_list_before_the_page_cap(db):
    """P10: an endpoint that returns the same page twice cannot be paged forever."""
    seed_token(db)
    page = [tp_item(addr(f"rep-{i}"), created_ts=T1000 + i) for i in range(20)]
    pages = {(MINT, 1): tp_body(page), (MINT, 2): tp_body(page)}
    calls: list = []

    result = resolve(db, pages, max_pages=4, calls=calls)

    assert len(calls) == 2  # the repeat stops it, not the 4-page cap
    assert result.outcome == "ok"
    assert result.counters["mints_incomplete"] == 0
    assert rows(db, "SELECT * FROM token_flag WHERE flag = 'pool_list_truncated'") == []


def test_dry_run_writes_nothing(db):
    launch = addr("dry-launch")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body([tp_item(launch, created_ts=T1000),
                                 tp_item(addr("dry-new"), created_ts=T1200)])}

    result = resolve(db, pages, dry_run=True)

    assert result.dry_run is True
    assert result.mints[0].status == "resolved"
    assert result.mints[0].canonical_pool == launch
    assert rows(db, "SELECT canonical_pool FROM token")[0]["canonical_pool"] is None
    assert len(rows(db, "SELECT address FROM pool")) == 1
    assert rows(db, "SELECT * FROM token_flag") == []


def test_invariants_hold_after_resolution(db):
    launch, sibling, expansion = addr("inv-l"), addr("inv-s"), addr("inv-e")
    seed_token(db)
    seed_pool(db, launch, created_ts=T1000)
    pages = {(MINT, 1): tp_body([
        tp_item(launch, created_ts=T1000),
        tp_item(sibling, created_ts=T1000 + HOUR),
        tp_item(expansion, created_ts=T1000 + 2 * 86400),
    ])}
    resolve(db, pages)

    assert check_invariants(db) == []


def test_work_list_selects_only_unresolved_work(db):
    resolved_mint = MINT
    unknown_mint = addr("needs-work")
    frozen_mint = addr("frozen")
    excluded_mint = addr("excluded-token")

    seed_token(db, mint=resolved_mint, state="RESOLVED", launch_ts=T1000,
               canonical=addr("done"), confidence="HIGH")
    seed_pool(db, addr("done"), mint=resolved_mint, relation="canonical")
    seed_token(db, mint=unknown_mint, state="RESOLVED", launch_ts=T1000)
    seed_pool(db, addr("fresh-pool"), mint=unknown_mint, relation="unknown")
    seed_token(db, mint=frozen_mint, state="FROZEN", launch_ts=T1000, canonical=addr("f"))
    seed_pool(db, addr("f"), mint=frozen_mint, relation="canonical")
    seed_token(db, mint=excluded_mint, state="EXCLUDED", launch_ts=T1000)
    seed_pool(db, addr("e"), mint=excluded_mint, relation="excluded")

    selected = select_work(db, ResolveOptions())

    assert selected == [unknown_mint]


def test_work_list_is_empty_when_everything_is_resolved(db):
    seed_token(db, state="RESOLVED", launch_ts=T1000, canonical=POOL, confidence="HIGH")
    seed_pool(db, POOL, relation="canonical")

    result = resolve(db, {}, mints=None, run_id="resolve-empty")

    assert result.outcome == "ok"
    assert result.exit_code == 0
    assert result.counters["mints_considered"] == 0


def test_report_is_sanitized(db):
    seed_token(db)
    seed_pool(db, POOL, created_ts=T1000)
    result = resolve(db, {(MINT, 1): tp_body([tp_item(POOL, created_ts=T1000)])})

    report = json.dumps(result.to_report())

    assert TEST_API_KEY not in report
    assert "x-cg-pro-api-key" not in report
    assert json.loads(report)["mints"][0]["mint"] == MINT
    assert json.loads(report)["mints"][0]["canonical_pool"] == POOL


def test_options_validate_input():
    with pytest.raises(ValueError):
        ResolveOptions(max_pages=0)
    with pytest.raises(ValueError):
        ResolveOptions(mints=())
    with pytest.raises(Exception):
        ResolveOptions(mints=("not base58!",))
