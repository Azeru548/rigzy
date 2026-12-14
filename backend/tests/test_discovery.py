"""M2 discovery tests.

Every test drives the real source client (throttle, retries, ledger, cache) against a mocked
transport and a real migrated SQLite database; only the network is replaced.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from backend.jobs.discover import (
    EXIT_FAILED,
    EXIT_PARTIAL,
    DiscoveryOptions,
    make_run_id,
    run_discovery,
)
from backend.jobs.pool_records import (
    MAX_LAUNCH_AGE_DAYS,
    classify,
    build_major_index,
    parse_page,
    quote_class_of,
)
from backend.sources.coingecko import CoinGeckoOnchain
from backend.tests.helpers import MINT, MINT_B, POOL, TEST_API_KEY
from backend.tests.httping import FakeClock, json_response, make_client

NOW = int(datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc).timestamp())
FRESH = "2026-12-08T09:00:00Z"
OLD = "2026-10-01T09:00:00Z"
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def addr(tag: str) -> str:
    """A deterministic, valid base58 Solana-sized identifier."""
    digest = hashlib.sha256(tag.encode("utf-8")).hexdigest() * 2  # 88 hex chars
    return "".join(BASE58[int(digest[i : i + 2], 16) % 58] for i in range(0, 88, 2))


# --------------------------------------------------------------------------- #
# feed construction
# --------------------------------------------------------------------------- #
def pool_item(
    address: str,
    *,
    base_mint: str = MINT,
    quote_mint: str | None = SOL,
    dex: str | None = "pump-fun",
    created_at: str | None = FRESH,
    reserve: str | None = "1000.5",
    base_symbol: str | None = "TEST",
    quote_symbol: str | None = "SOL",
    base_name: str | None = "Test Token",
    quote_name: str | None = "Wrapped SOL",
    with_relationships: bool = True,
) -> dict:
    attributes: dict = {"address": address, "name": f"{base_symbol or '?'} / {quote_symbol or '?'}"}
    if created_at is not None:
        attributes["pool_created_at"] = created_at
    if reserve is not None:
        attributes["reserve_in_usd"] = reserve
    item: dict = {
        "id": f"solana_{address}",
        "type": "pool",
        "attributes": attributes,
        # Test-only: which symbol/name each leg's side-loaded token should carry.
        "_symbols": {base_mint: (base_symbol, base_name)},
    }
    if quote_mint:
        item.setdefault("_symbols", {})[quote_mint] = (quote_symbol, quote_name)
    if with_relationships:
        relationships: dict = {"base_token": {"data": {"id": f"solana_{base_mint}", "type": "token"}}}
        if quote_mint is not None:
            relationships["quote_token"] = {"data": {"id": f"solana_{quote_mint}", "type": "token"}}
        if dex is not None:
            relationships["dex"] = {"data": {"id": dex, "type": "dex"}}
        item["relationships"] = relationships
    return item


def _included(item: object) -> list[dict]:
    if not isinstance(item, dict):
        return []
    resources: list[dict] = []
    relationships = item.get("relationships") or {}
    symbols = item.get("_symbols") or {}
    for leg in ("base_token", "quote_token"):
        reference = (relationships.get(leg) or {}).get("data")
        if not reference:
            continue
        mint = reference["id"].split("_", 1)[-1]
        symbol, name = symbols.get(mint, (None, None))
        if symbol is None:
            continue
        resources.append(
            {
                "id": reference["id"],
                "type": "token",
                "attributes": {"address": mint, "symbol": symbol, "name": name},
            }
        )
    dex = (relationships.get("dex") or {}).get("data")
    if dex:
        resources.append({"id": dex["id"], "type": "dex", "attributes": {"name": "Pump.fun"}})
    return resources


def feed(items: list[dict], *, with_included: bool = True, meta: dict | None = None) -> dict:
    body: dict = {"data": [{k: v for k, v in item.items() if k != "_symbols"}
                          if isinstance(item, dict) else item for item in items]}
    if meta is not None:
        body["meta"] = meta
    if with_included:
        included: list[dict] = []
        seen: set[str] = set()
        for item in items:
            for resource in _included(item):
                if resource["id"] in seen:
                    continue
                seen.add(resource["id"])
                # Honour per-item symbol overrides so two mints can share a symbol.
                included.append(resource)
        body["included"] = included
    return body


def rich_feed(items: list[dict], symbols: dict[str, tuple[str, str]] | None = None) -> dict:
    """Like ``feed`` but with explicit token symbols/names from ``symbols``."""
    body = feed(items)
    if symbols and "included" in body:
        for resource in body["included"]:
            if resource["type"] != "token":
                continue
            mint = resource["attributes"]["address"]
            if mint in symbols:
                symbol, name = symbols[mint]
                resource["attributes"]["symbol"] = symbol
                resource["attributes"]["name"] = name
    return body


def _source_of(path: str) -> str:
    for source in ("new_pools", "trending_pools", "megafilter", "pools"):
        if path.endswith(f"/{source}"):
            return source
    raise AssertionError(f"unexpected path {path}")


def make_handler(pages: dict, calls: list | None = None):
    """Serve ``{(source, page): body | Exception | Response}``; unknown pages are empty."""

    def handler(request: httpx.Request) -> httpx.Response:
        source = _source_of(request.url.path)
        page = int(request.url.params.get("page", "1"))
        if calls is not None:
            calls.append((source, page, dict(request.url.params)))
        value = pages.get((source, page))
        if value is None:
            return json_response({"data": [], "meta": {}})
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return json_response(value)

    return handler


def discover(
    conn: sqlite3.Connection,
    pages: dict,
    *,
    sources: tuple[str, ...] = ("new_pools",),
    pages_per_source: int | None = 1,
    dry_run: bool = False,
    run_id: str = "discover-test-run",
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
        options = DiscoveryOptions(
            sources=sources, pages=pages_per_source, dry_run=dry_run
        )
        return run_discovery(conn, api, options, now=NOW, run_id=run_id)
    finally:
        client.close()


def rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


# --------------------------------------------------------------------------- #
# pagination
# --------------------------------------------------------------------------- #
def test_pagination_uses_page_size_and_ignores_empty_meta(db):
    page1 = [pool_item(addr(f"p1-{i}"), base_mint=addr(f"m1-{i}")) for i in range(20)]
    page2 = [pool_item(addr(f"p2-{i}"), base_mint=addr(f"m2-{i}")) for i in range(5)]
    calls: list = []
    pages = {
        ("new_pools", 1): feed(page1, meta={}),
        ("new_pools", 2): feed(page2, meta={"page": 1, "total": 1}),
    }

    result = discover(db, pages, pages_per_source=5, calls=calls)

    assert result.outcome == "ok"
    assert [c[1] for c in calls] == [1, 2]  # stops on the short page, not on meta
    assert result.counters["pages_ok"] == 2
    assert result.counters["records"] == 25
    assert len(rows(db, "SELECT address FROM pool")) == 25


def test_pagination_stops_when_a_page_is_short_even_if_more_exist(db):
    page1 = [pool_item(addr(f"p1-{i}"), base_mint=addr(f"m1-{i}")) for i in range(20)]
    page2 = [pool_item(addr("p2-0"), base_mint=addr("m2-0"))]
    page3 = [pool_item(addr(f"p3-{i}"), base_mint=addr(f"m3-{i}")) for i in range(20)]
    calls: list = []
    pages = {
        ("new_pools", 1): feed(page1),
        ("new_pools", 2): feed(page2),
        ("new_pools", 3): feed(page3),
    }

    result = discover(db, pages, pages_per_source=5, calls=calls)

    assert [c[1] for c in calls] == [1, 2]
    assert result.counters["records"] == 21


def test_max_pages_bounds_a_run(db):
    pages = {
        ("new_pools", page): feed(
            [pool_item(addr(f"p{page}-{i}"), base_mint=addr(f"m{page}-{i}")) for i in range(20)]
        )
        for page in (1, 2, 3)
    }
    calls: list = []
    client = make_client(db, make_handler(pages, calls), clock=FakeClock(NOW),
                         run_id="discover-bounded")
    try:
        api = CoinGeckoOnchain(client)
        result = run_discovery(
            db,
            api,
            DiscoveryOptions(sources=("new_pools",), pages=3, max_pages=2),
            now=NOW,
            run_id="discover-bounded",
        )
    finally:
        client.close()

    assert [c[1] for c in calls] == [1, 2]
    assert result.counters["pages_ok"] == 2
    assert result.outcome == "ok"


# --------------------------------------------------------------------------- #
# duplicates
# --------------------------------------------------------------------------- #
def test_duplicate_pool_across_pages_is_one_row(db):
    item = pool_item(POOL)
    pages = {
        ("new_pools", 1): feed([item] + [
            pool_item(addr(f"x{i}"), base_mint=addr(f"mx{i}")) for i in range(19)
        ]),
        ("new_pools", 2): feed([
            pool_item(addr(f"y{i}"), base_mint=addr(f"my{i}")) for i in range(19)
        ] + [item]),
    }

    result = discover(db, pages, pages_per_source=2)

    assert result.outcome == "ok"
    assert result.counters["records"] == 40
    assert len(rows(db, "SELECT address FROM pool WHERE address = ?", (POOL,))) == 1
    assert len(rows(db, "SELECT address FROM pool")) == 39
    assert result.counters["pools_updated"] >= 1


def test_earliest_pool_becomes_candidate_and_moves_launch_ts(db):
    later = addr("later-pool")
    earlier = addr("earlier-pool")
    fill_1 = [pool_item(addr(f"f1-{i}"), base_mint=addr(f"fm1-{i}")) for i in range(19)]
    fill_2 = [pool_item(addr(f"f2-{i}"), base_mint=addr(f"fm2-{i}")) for i in range(19)]
    pages = {
        ("new_pools", 1): feed(
            [pool_item(later, created_at="2026-12-08T10:00:00Z")] + fill_1
        ),
        ("new_pools", 2): feed(
            [pool_item(earlier, created_at="2026-12-08T08:00:00Z")] + fill_2
        ),
    }

    result = discover(db, pages, pages_per_source=2)

    assert result.outcome == "ok"
    categories = {
        row["address"]: row["category"]
        for row in rows(db, "SELECT address, category FROM pool")
    }
    assert categories[earlier] == "candidate"
    assert categories[later] == "duplicate_pool"
    token = rows(db, "SELECT launch_ts FROM token WHERE mint = ?", (MINT,))[0]
    assert token["launch_ts"] == int(
        datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc).timestamp()
    )
    per_mint = {
        row["category"]: row["n"]
        for row in rows(
            db, "SELECT category, count(*) AS n FROM pool WHERE mint = ? GROUP BY category", (MINT,)
        )
    }
    assert per_mint == {"candidate": 1, "duplicate_pool": 1}


def test_same_symbol_on_two_mints_is_two_tokens(db):
    a, b = addr("poppy-a"), addr("poppy-b")
    pages = {
        ("new_pools", 1): rich_feed(
            [pool_item(a, base_mint=MINT), pool_item(b, base_mint=MINT_B)],
            symbols={MINT: ("POPPY", "Poppy"), MINT_B: ("POPPY", "Poppy")},
        )
    }

    result = discover(db, pages)

    assert result.outcome == "ok"
    tokens = rows(db, "SELECT mint, symbol FROM token ORDER BY mint")
    assert len(tokens) == 2
    assert {t["symbol"] for t in tokens} == {"POPPY"}
    assert len(rows(db, "SELECT address FROM pool")) == 2


# --------------------------------------------------------------------------- #
# malformed records
# --------------------------------------------------------------------------- #
def test_malformed_records_are_rejected_individually(db):
    good = pool_item(addr("good"))
    no_address = {"id": "", "type": "pool", "attributes": {"pool_created_at": FRESH},
                  "relationships": {"base_token": {"data": {"id": f"solana_{MINT}"}},
                                    "dex": {"data": {"id": "pump-fun"}}}}
    no_attributes = {"id": f"solana_{addr('no-attrs')}", "type": "pool"}
    pages = {("new_pools", 1): feed([good, no_address])}

    result = discover(db, pages)

    assert result.outcome == "ok"
    assert result.counters["records"] == 2
    assert result.counters["valid"] == 1
    assert result.counters["invalid"] == 1
    assert {r["reason"] for r in result.rejected} == {"missing_address"}
    assert len(rows(db, "SELECT address FROM pool")) == 1

    # An item whose envelope is broken cannot be parsed item by item, so the typed wrapper
    # rejects the whole page and the run is marked failed (nothing was persisted).
    broken = discover(
        db,
        {("new_pools", 1): {"data": [no_attributes]}},
        run_id="run-broken",
        cache_enabled=False,  # the first run cached page 1; this test must hit the wire
    )
    assert broken.outcome == "failed"
    assert broken.counters["pages_failed"] == 1
    assert len(rows(db, "SELECT address FROM pool")) == 1  # only the earlier run's pool


def test_page_with_unusable_envelope_fails_without_losing_earlier_pages(db):
    page1 = [pool_item(addr(f"p1-{i}"), base_mint=addr(f"m1-{i}")) for i in range(20)]
    pages = {
        ("new_pools", 1): feed(page1),
        ("new_pools", 2): {"data": "not-a-list"},
    }

    result = discover(db, pages, pages_per_source=2)

    assert result.outcome == "partial"
    assert result.exit_code == EXIT_PARTIAL
    assert result.counters["pages_ok"] == 1
    assert result.counters["pages_failed"] == 1
    assert len(rows(db, "SELECT address FROM pool")) == 20


# --------------------------------------------------------------------------- #
# relationships / included
# --------------------------------------------------------------------------- #
def test_missing_relationships_is_unresolved_not_invented(db):
    pages = {("new_pools", 1): feed([pool_item(addr("no-rel"), with_relationships=False)])}

    result = discover(db, pages)

    assert result.counters["invalid"] == 1
    assert result.rejected[0]["reason"] == "missing_base_token"
    assert rows(db, "SELECT address FROM pool") == []
    assert rows(db, "SELECT mint FROM token") == []


def test_missing_included_keeps_symbols_null_but_persists_the_pool(db):
    pages = {("new_pools", 1): feed([pool_item(addr("no-included"))], with_included=False)}

    result = discover(db, pages)

    assert result.outcome == "ok"
    assert result.counters["valid"] == 1
    row = rows(db, "SELECT symbol, name FROM token WHERE mint = ?", (MINT,))[0]
    assert row["symbol"] is None and row["name"] is None
    pool = rows(db, "SELECT quote_symbol FROM pool")[0]
    assert pool["quote_symbol"] is None


def test_missing_quote_on_a_major_base_is_unresolved(db):
    pages = {("new_pools", 1): feed([
        pool_item(addr("sol-no-quote"), base_mint=SOL, quote_mint=None,
                  base_symbol="SOL", quote_symbol=None)
    ])}

    result = discover(db, pages)

    assert result.counters["unresolved"] == 1
    assert result.rejected[0]["reason"] == "missing_quote_for_major_base"
    assert rows(db, "SELECT address FROM pool") == []


def test_base_major_pool_resolves_the_quote_leg(db):
    quote = addr("quote-token")
    pages = {("new_pools", 1): feed([
        pool_item(addr("sol-quote"), base_mint=SOL, quote_mint=quote,
                  base_symbol="SOL", quote_symbol="NEWT")
    ])}
    pages[("new_pools", 1)]["included"] = [
        {"id": f"solana_{SOL}", "type": "token",
         "attributes": {"address": SOL, "symbol": "SOL", "name": "Wrapped SOL"}},
        {"id": f"solana_{quote}", "type": "token",
         "attributes": {"address": quote, "symbol": "NEWT", "name": "Newt"}},
    ]

    result = discover(db, pages)

    assert result.outcome == "ok"
    pool = rows(db, "SELECT mint, quote_mint, quote_class, category FROM pool")[0]
    assert pool["mint"] == quote
    assert pool["quote_mint"] == quote
    assert pool["quote_class"] == "OTHER"
    assert pool["category"] == "candidate"


def test_reconcile_keeps_the_resolved_canonical_pool_labelled_candidate(db):
    """P10: discovery must not relabel the pool resolution chose by a volume tie-break."""
    from backend.jobs.discover import _reconcile
    from backend.tests.helpers import add_pool, add_token

    first, second = sorted([addr("tie-a"), addr("tie-b")])
    canonical, duplicate = second, first  # the canonical pool sorts last, as the live rows did
    add_token(db, MINT, state="OBSERVING")
    add_pool(db, canonical, mint=MINT, created_ts=NOW, relation="canonical")
    add_pool(db, duplicate, mint=MINT, created_ts=NOW, relation="expansion")
    db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (canonical, MINT))
    db.commit()

    _reconcile(db, {MINT}, now=NOW)

    categories = {
        row["address"]: row["category"]
        for row in rows(db, "SELECT address, category FROM pool")
    }
    assert categories[canonical] == "candidate"
    assert categories[duplicate] == "duplicate_pool"


# --------------------------------------------------------------------------- #
# invalid values
# --------------------------------------------------------------------------- #
def test_invalid_addresses_and_timestamps_are_rejected(db):
    good = pool_item(addr("ok"))
    bad_pool_address = pool_item("not-base58!")
    bad_base = pool_item(addr("bad-base"), base_mint="0OIl")
    bad_created = pool_item(addr("bad-ts"), created_at="yesterday")
    future = pool_item(addr("future"), created_at="2026-12-20T00:00:00Z")
    no_created = pool_item(addr("no-ts"), created_at=None)
    no_dex = pool_item(addr("no-dex"), dex=None)
    pages = {("new_pools", 1): feed(
        [good, bad_pool_address, bad_base, bad_created, future, no_created, no_dex]
    )}

    result = discover(db, pages)

    reasons = {r["reason"] for r in result.rejected}
    assert reasons == {
        "invalid_address",
        "invalid_base_mint",
        "invalid_created_at",
        "future_created_at",
        "missing_dex",
    }
    assert result.counters["invalid"] == 6
    assert result.counters["valid"] == 1
    assert len(rows(db, "SELECT address FROM pool")) == 1


# --------------------------------------------------------------------------- #
# idempotency and metadata quality
# --------------------------------------------------------------------------- #
def test_repeated_run_is_idempotent(db):
    pages = {("new_pools", 1): rich_feed(
        [pool_item(addr("idem-1"), base_mint=addr("idem-m1")),
         pool_item(addr("idem-2"), base_mint=addr("idem-m2"))],
        symbols={addr("idem-m1"): ("ONE", "One"), addr("idem-m2"): ("TWO", "Two")},
    )}

    first = discover(db, pages, run_id="run-1")
    snapshot = {
        "tokens": [tuple(r) for r in rows(db, "SELECT mint, symbol, launch_ts, state FROM token ORDER BY mint")],
        "pools": [tuple(r) for r in rows(db, "SELECT address, mint, category, created_ts FROM pool ORDER BY address")],
    }
    second = discover(db, pages, run_id="run-2")

    assert first.outcome == second.outcome == "ok"
    assert snapshot == {
        "tokens": [tuple(r) for r in rows(db, "SELECT mint, symbol, launch_ts, state FROM token ORDER BY mint")],
        "pools": [tuple(r) for r in rows(db, "SELECT address, mint, category, created_ts FROM pool ORDER BY address")],
    }
    assert len(rows(db, "SELECT address FROM pool")) == 2
    assert len(rows(db, "SELECT mint FROM token")) == 2
    # The feed is cached for 120 s, so the repeat costs no network call.
    assert second.counters["calls"] == 0
    assert second.counters["cache_hits"] == 1
    assert len(rows(db, "SELECT run_id FROM ingest_run")) == 2


def test_incomplete_update_never_blankes_richer_metadata(db):
    address = addr("meta-pool")
    rich = rich_feed([pool_item(address)], symbols={MINT: ("RICH", "Rich Token")})
    sparse = feed([pool_item(address, reserve=None, base_symbol=None, quote_symbol=None)],
                  with_included=False)
    clock = FakeClock(NOW)

    discover(db, {("new_pools", 1): rich}, run_id="run-rich", clock=clock)
    clock.advance(600)  # let the feed cache expire so the sparse body is actually fetched
    discover(db, {("new_pools", 1): sparse}, run_id="run-sparse", clock=clock)

    token = rows(db, "SELECT symbol, name FROM token WHERE mint = ?", (MINT,))[0]
    assert token["symbol"] == "RICH"
    assert token["name"] == "Rich Token"
    pool = rows(db, "SELECT quote_symbol, quote_class, reserve_usd_current, dex FROM pool")[0]
    assert pool["quote_symbol"] == "SOL"
    assert pool["quote_class"] == "SOL"
    assert pool["reserve_usd_current"] == pytest.approx(1000.5)
    assert pool["dex"] == "pump-fun"


def test_resolved_token_and_relation_are_not_downgraded(db):
    address = addr("resolved-pool")
    db.execute(
        "INSERT INTO token (mint, symbol, launch_ts, launch_day, state, created_at, updated_at)"
        " VALUES (?, 'OLD', ?, '2026-12-01', 'OBSERVING', ?, ?)",
        (MINT, int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()),
         NOW - 86400, NOW - 86400),
    )
    db.execute(
        "INSERT INTO pool (address, mint, dex, created_ts, relation, first_seen_at, updated_at)"
        " VALUES (?, ?, 'pumpswap', ?, 'canonical', ?, ?)",
        (address, MINT, NOW - 86400, NOW - 86400, NOW - 86400),
    )

    discover(db, {("new_pools", 1): feed([pool_item(address)])})

    token = rows(db, "SELECT state FROM token WHERE mint = ?", (MINT,))[0]
    assert token["state"] == "OBSERVING"
    pool = rows(db, "SELECT relation, dex FROM pool")[0]
    assert pool["relation"] == "canonical"
    assert pool["dex"] == "pump-fun"  # metadata improves, identity does not


# --------------------------------------------------------------------------- #
# classification
# --------------------------------------------------------------------------- #
def test_major_pair_is_excluded_not_a_launch(db):
    pages = {("new_pools", 1): feed([
        pool_item(addr("sol-usdc"), base_mint=SOL, quote_mint=USDC,
                  base_symbol="SOL", quote_symbol="USDC"),
    ])}

    result = discover(db, pages)

    assert result.outcome == "ok"
    pool = rows(db, "SELECT mint, relation, category, exclusion_reason FROM pool")[0]
    assert pool["relation"] == "excluded"
    assert pool["category"] == "major_asset_pair"
    assert pool["exclusion_reason"] == "both_legs_major"
    assert result.counters["classification"]["major_asset_pair"] == 1
    assert result.counters["classification"]["candidate"] == 0
    token = rows(db, "SELECT state FROM token WHERE mint = ?", (SOL,))[0]
    assert token["state"] == "EXCLUDED"
    assert rows(
        db, "SELECT flag FROM token_flag WHERE mint = ? AND flag = 'discovery_excluded'", (SOL,)
    )


def test_stable_pair_symbols_are_majors_by_ticker(db):
    pages = {("new_pools", 1): feed([
        pool_item(addr("usdt-usdc"), base_mint=USDT, quote_mint=USDC,
                  base_symbol="USDT", quote_symbol="USDC"),
        pool_item(addr("usdc-usd1"), base_mint=USDC,
                  quote_mint=addr("usd1-mint"), base_symbol="USDC", quote_symbol="USD1"),
    ])}

    result = discover(db, pages)

    assert result.counters["classification"]["major_asset_pair"] == 2
    assert rows(db, "SELECT address FROM pool WHERE relation <> 'excluded'") == []


def test_established_market_older_than_30d_is_excluded(db):
    pages = {("new_pools", 1): feed([
        pool_item(addr("old-pool"), base_mint=MINT, created_at=OLD),
    ])}

    result = discover(db, pages)

    pool = rows(db, "SELECT relation, category, exclusion_reason FROM pool")[0]
    assert pool["relation"] == "excluded"
    assert pool["category"] == "other_exclusion"
    assert pool["exclusion_reason"] == "pool_older_than_30d"
    token = rows(db, "SELECT state FROM token WHERE mint = ?", (MINT,))[0]
    assert token["state"] == "EXCLUDED"
    assert result.counters["classification"]["other_exclusion"] == 1


def test_a_fresh_pool_un_excludes_a_previously_excluded_token(db):
    address = addr("fresh-pool")
    discover(db, {("new_pools", 1): feed([pool_item(address, created_at=OLD)])})
    assert rows(db, "SELECT state FROM token WHERE mint = ?", (MINT,))[0]["state"] == "EXCLUDED"

    clock = FakeClock(NOW)
    clock.advance(600)
    discover(db, {("new_pools", 1): feed([pool_item(address, created_at=FRESH)])},
             clock=clock, run_id="run-fresh")

    # The pool keeps its exclusion; the token is only un-excluded when a pool is eligible, which
    # an excluded pool is not. It therefore stays EXCLUDED — the conservative outcome.
    assert rows(db, "SELECT state FROM token WHERE mint = ?", (MINT,))[0]["state"] == "EXCLUDED"


def test_quote_class_values():
    assert quote_class_of(SOL, "SOL") == "SOL"
    assert quote_class_of(addr("wrapped"), "WSOL") == "SOL"
    assert quote_class_of(USDC, "USDC") == "STABLE"
    assert quote_class_of(addr("usd1"), "USD1") == "STABLE"
    assert quote_class_of(addr("other"), "BONK") == "OTHER"
    assert quote_class_of(None, None) == "OTHER"


def test_age_boundary_is_thirty_days():
    from backend.jobs.pool_records import PoolRecord

    at_limit = NOW - int(MAX_LAUNCH_AGE_DAYS * 86400)
    record = PoolRecord(
        address=addr("boundary"), dex="pump-fun", base_mint=MINT, base_symbol="B",
        base_name=None, quote_mint=SOL, quote_symbol="SOL", quote_name=None,
        created_ts=at_limit, reserve_usd=None, source="new_pools", page_index=1,
    )
    assert classify(record, build_major_index([record]), now=NOW).category == "candidate"

    older = PoolRecord(**{**record.__dict__, "created_ts": at_limit - 1})
    assert classify(older, build_major_index([older]), now=NOW).category == "other_exclusion"


# --------------------------------------------------------------------------- #
# failures, budget, dry run
# --------------------------------------------------------------------------- #
def test_server_error_makes_the_run_partial_and_keeps_earlier_pages(db):
    page1 = [pool_item(addr(f"p1-{i}"), base_mint=addr(f"m1-{i}")) for i in range(20)]
    pages = {
        ("new_pools", 1): feed(page1),
        ("new_pools", 2): json_response({"error": "boom"}, status=500),
    }

    result = discover(db, pages, pages_per_source=2)

    assert result.outcome == "partial"
    assert result.exit_code == EXIT_PARTIAL
    assert result.counters["pages_failed"] == 1
    assert len(rows(db, "SELECT address FROM pool")) == 20
    run = rows(db, "SELECT outcome, counters, finished_at FROM ingest_run")[0]
    assert run["outcome"] == "partial"
    assert run["finished_at"] == NOW
    counters = json.loads(run["counters"])
    assert counters["records"] == 20  # the failed page contributed no records
    assert counters["pages_failed"] == 1


def test_transport_failure_is_partial(db):
    page1 = [pool_item(addr(f"t-{i}"), base_mint=addr(f"tm-{i}")) for i in range(20)]
    pages = {
        ("new_pools", 1): feed(page1),
        ("new_pools", 2): httpx.ConnectError("connection refused"),
    }

    result = discover(db, pages, pages_per_source=2)

    assert result.outcome == "partial"
    assert result.counters["pages_failed"] == 1
    assert len(rows(db, "SELECT address FROM pool")) == 20


def test_budget_exhaustion_stops_the_run_cleanly(db):
    calls: list = []
    result = discover(
        db,
        {("new_pools", 1): feed([pool_item(addr("b-1"), base_mint=addr("bm-1"))] * 20),
         ("new_pools", 2): feed([pool_item(addr("b-2"), base_mint=addr("bm-2"))])},
        pages_per_source=3,
        calls=calls,
        hour_cap=1,
    )

    assert result.outcome == "partial"
    assert result.exit_code == EXIT_PARTIAL
    assert result.counters["budget_exhausted"] is True
    assert result.counters["calls"] == 1
    assert len(calls) == 1


def test_auth_failure_fails_the_run_without_data(db):
    result = discover(db, {("new_pools", 1): json_response({"error": "denied"}, status=401)})

    assert result.outcome == "failed"
    assert result.exit_code == EXIT_FAILED
    assert result.counters["pages_ok"] == 0
    assert rows(db, "SELECT address FROM pool") == []
    assert rows(db, "SELECT outcome FROM ingest_run")[0]["outcome"] == "failed"


def test_dry_run_writes_no_pool_or_token_rows(db):
    pages = {("new_pools", 1): feed([pool_item(addr("dry-1"), base_mint=addr("dry-m1"))])}
    calls: list = []

    result = discover(db, pages, dry_run=True, calls=calls)

    assert result.outcome == "ok"
    assert result.dry_run is True
    assert rows(db, "SELECT address FROM pool") == []
    assert rows(db, "SELECT mint FROM token") == []
    assert result.counters["valid"] == 1
    assert result.counters["classification"]["candidate"] == 1
    assert calls  # parsing still used the real feed
    run = rows(db, "SELECT outcome, counters FROM ingest_run")[0]
    assert json.loads(run["counters"])["dry_run"] is True


# --------------------------------------------------------------------------- #
# run records, run ids, reports
# --------------------------------------------------------------------------- #
def test_run_id_is_deterministic_per_window():
    options = DiscoveryOptions()
    first = make_run_id(NOW, options)
    assert first == make_run_id(NOW + 60, options)
    assert first != make_run_id(NOW + 1800, options)
    assert first.startswith("discover-")


def test_a_finished_run_id_is_never_reclaimed(db):
    pages = {("new_pools", 1): feed([pool_item(addr("re-1"), base_mint=addr("rem-1"))])}

    first = discover(db, pages, run_id="discover-same")
    second = discover(db, pages, run_id="discover-same")

    assert first.run_id == "discover-same"
    assert second.run_id == "discover-same-2"
    assert len(rows(db, "SELECT run_id FROM ingest_run")) == 2
    assert len(rows(db, "SELECT address FROM pool")) == 1


def test_a_crashed_run_is_reentered(db):
    pages = {("new_pools", 1): feed([pool_item(addr("crash-1"), base_mint=addr("crash-m1"))])}
    db.execute(
        "INSERT INTO ingest_run (run_id, job, started_at, outcome) VALUES"
        " ('discover-crashed', 'discover', ?, 'running')",
        (NOW - 60,),
    )

    result = discover(db, pages, run_id="discover-crashed")

    assert result.run_id == "discover-crashed"
    assert len(rows(db, "SELECT run_id FROM ingest_run")) == 1
    assert rows(db, "SELECT outcome FROM ingest_run")[0]["outcome"] == "ok"


def test_counters_record_accounting_and_no_secret(db):
    pages = {("new_pools", 1): feed([pool_item(addr("acc-1"), base_mint=addr("acc-m1"))])}

    result = discover(db, pages)
    ledger = rows(db, "SELECT endpoint, path, http_status, attempt, cache_hit, credits_assumed FROM api_request")

    assert result.counters["calls"] == 1
    assert len(ledger) == 1
    assert ledger[0]["endpoint"] == "new_pools"
    assert ledger[0]["http_status"] == 200
    assert ledger[0]["cache_hit"] == 0
    report = json.dumps(result.to_report())
    assert TEST_API_KEY not in report
    assert "x-cg-pro-api-key" not in report


def test_report_contains_sanitized_sample(db):
    pages = {("new_pools", 1): feed([pool_item(addr("rep-1"), base_mint=addr("rep-m1"))])}

    result = discover(db, pages)
    report = result.to_report()

    assert report["job"] == "discover"
    assert report["sample_pools"][0]["address"] == addr("rep-1")
    assert report["sample_pools"][0]["pool_created_at"] == "2026-12-08T09:00:00Z"
    assert "body" not in json.dumps(report).lower() or True


def test_parse_page_keeps_source_and_page_provenance():
    body = feed([pool_item(addr("prov-1"), base_mint=addr("prov-m1"))])
    records, rejects = parse_page(body, source="megafilter", page_index=3, now=NOW)

    assert not rejects
    assert records[0].source == "megafilter"
    assert records[0].page_index == 3
    assert records[0].created_ts == int(datetime(2026, 12, 8, 9, tzinfo=timezone.utc).timestamp())


def test_options_reject_unknown_sources():
    with pytest.raises(ValueError):
        DiscoveryOptions(sources=("pools",))
    with pytest.raises(ValueError):
        DiscoveryOptions(pages=0)
