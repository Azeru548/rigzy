"""Transport behaviour: success, auth, retries, malformed payloads, accounting, redaction."""

from __future__ import annotations

import sqlite3

import httpx
import pytest

from backend.sources.client import ClientConfig
from backend.sources.coingecko import CoinGeckoOnchain
from backend.sources.errors import (
    AuthError,
    MalformedResponse,
    MissingApiKey,
    RateLimited,
    RequestRejected,
    ServerError,
    SourceError,
    TransportFailure,
    UnknownEndpoint,
)
from backend.tests.helpers import HOUR, LAUNCH_HOUR, MINT, POOL, TEST_API_KEY, add_run
from backend.tests.httping import (
    FEED_BODY,
    FakeClock,
    SleepRecorder,
    json_response,
    make_client,
    ohlcv_body,
    text_response,
)


def ledger(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM api_request ORDER BY id").fetchall()


def test_successful_request_is_parsed_and_recorded(db: sqlite3.Connection) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response(FEED_BODY)

    client = make_client(db, handler)
    page = CoinGeckoOnchain(client).new_pools()

    assert [item["attributes"]["address"] for item in page.items] == [POOL, "pool-2"]
    assert seen[0].url.path == "/api/v3/onchain/networks/solana/new_pools"
    assert seen[0].url.params["include"] == "base_token,quote_token,dex"

    rows = ledger(db)
    assert len(rows) == 1
    row = rows[0]
    assert (row["endpoint"], row["http_status"]) == ("new_pools", 200)
    assert row["cache_hit"] == 0
    assert row["attempt"] == 1
    assert row["credits_assumed"] == 1
    assert row["latency_ms"] >= 0
    assert row["requested_at"] > 0
    assert row["error"] is None
    assert row["run_id"] is None


def test_run_id_is_carried_into_the_ledger(db: sqlite3.Connection) -> None:
    """The ledger points at the ingest run, so a call is attributable to a job run."""
    run_id = "observe-20261204T0230Z-abcd1234"
    add_run(db, run_id)
    client = make_client(db, lambda request: json_response(FEED_BODY))
    client._run_id = run_id
    CoinGeckoOnchain(client).new_pools()
    assert ledger(db)[0]["run_id"] == run_id


def test_missing_api_key_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COINGECKO_API_KEY", raising=False)
    with pytest.raises(MissingApiKey):
        ClientConfig.from_env({})
    with pytest.raises(MissingApiKey):
        ClientConfig(api_key="")


def test_config_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    config = ClientConfig.from_env(
        {"COINGECKO_API_KEY": "abc", "BUDGET_HOUR_CAP": "50", "CG_RATE_LIMIT": "1.5"}
    )
    assert config.api_key == "abc"
    assert config.hour_cap == 50
    assert config.rate_per_second == 1.5
    assert config.day_cap == 12000


def test_config_rejects_bad_numbers() -> None:
    with pytest.raises(SourceError):
        ClientConfig.from_env({"COINGECKO_API_KEY": "abc", "BUDGET_DAY_CAP": "lots"})


def test_authentication_failure_is_not_retried(db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return text_response('{"error":"invalid api key"}', 401)

    client = make_client(db, handler)
    with pytest.raises(AuthError):
        CoinGeckoOnchain(client).new_pools()

    assert len(calls) == 1
    rows = ledger(db)
    assert len(rows) == 1
    assert rows[0]["http_status"] == 401
    assert rows[0]["attempt"] == 1


def test_forbidden_is_an_auth_error(db: sqlite3.Connection) -> None:
    client = make_client(db, lambda request: text_response("forbidden", 403))
    with pytest.raises(AuthError):
        CoinGeckoOnchain(client).new_pools()


def test_rate_limit_honours_retry_after(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return text_response("slow down", 429, headers={"Retry-After": "5"})
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    page = CoinGeckoOnchain(client).new_pools()

    assert page.items
    assert len(calls) == 2
    assert sleep.total() >= 5.0
    rows = ledger(db)
    assert [(r["attempt"], r["http_status"]) for r in rows] == [(1, 429), (2, 200)]


def test_rate_limit_without_retry_after_uses_backoff(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return text_response("slow down", 429)
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).new_pools()

    assert 2.0 <= sleep.calls[0] <= 2.5  # 2s + up to 25% jitter


def test_persistent_rate_limit_gives_up_after_three_attempts(db: sqlite3.Connection) -> None:
    client = make_client(db, lambda request: text_response("slow down", 429))
    with pytest.raises(RateLimited):
        CoinGeckoOnchain(client).new_pools()

    rows = ledger(db)
    assert len(rows) == 3
    assert [r["attempt"] for r in rows] == [1, 2, 3]
    assert {r["http_status"] for r in rows} == {429}


def test_server_error_is_retried_then_succeeds(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return text_response("boom", 500)
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).new_pools()

    assert len(calls) == 2
    assert 2.0 <= sleep.calls[0] <= 2.6
    rows = ledger(db)
    assert [(r["attempt"], r["http_status"]) for r in rows] == [(1, 500), (2, 200)]


def test_persistent_server_error_gives_up(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    client = make_client(db, lambda request: text_response("boom", 503), clock=clock, sleep=sleep)
    with pytest.raises(ServerError):
        CoinGeckoOnchain(client).new_pools()

    assert len(ledger(db)) == 3
    # 2s then 5s, both with bounded jitter
    assert sleep.calls[0] >= 2.0 and sleep.calls[1] >= 5.0


def test_timeout_is_retried_then_succeeds(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("simulated timeout")
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).new_pools()

    rows = ledger(db)
    assert [(r["attempt"], r["http_status"]) for r in rows] == [(1, None), (2, 200)]
    assert "timeout" in (rows[0]["error"] or "").lower()


def test_persistent_timeout_raises_transport_failure(db: sqlite3.Connection) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout")

    client = make_client(db, handler)
    with pytest.raises(TransportFailure):
        CoinGeckoOnchain(client).new_pools()

    rows = ledger(db)
    assert len(rows) == 3
    assert all(r["http_status"] is None for r in rows)


def test_malformed_json_is_rejected_safely(db: sqlite3.Connection) -> None:
    client = make_client(db, lambda request: text_response("<html>nope</html>", 200))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).new_pools()

    rows = ledger(db)
    assert rows[0]["http_status"] == 200
    assert "malformed JSON" in (rows[0]["error"] or "")
    assert db.execute("SELECT count(*) FROM http_cache").fetchone()[0] == 0


def test_json_that_is_not_an_object_is_rejected(db: sqlite3.Connection) -> None:
    client = make_client(db, lambda request: json_response([1, 2, 3]))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).new_pools()


def test_missing_attributes_in_a_feed_item_is_rejected(db: sqlite3.Connection) -> None:
    body = {"data": [{"id": "x", "type": "pool"}]}
    client = make_client(db, lambda request: json_response(body))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).new_pools()
    # the bad body must not stay cached
    assert db.execute("SELECT count(*) FROM http_cache").fetchone()[0] == 0


def test_missing_ohlcv_list_is_rejected(db: sqlite3.Connection) -> None:
    body = {"data": {"id": "x", "attributes": {}}}
    client = make_client(db, lambda request: json_response(body))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).pool_ohlcv(POOL)


def test_short_ohlcv_row_is_rejected(db: sqlite3.Connection) -> None:
    body = {"data": {"attributes": {"ohlcv_list": [[LAUNCH_HOUR, 1, 2]]}}}
    client = make_client(db, lambda request: json_response(body))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).pool_ohlcv(POOL)


def test_non_numeric_ohlcv_row_is_rejected(db: sqlite3.Connection) -> None:
    body = {"data": {"attributes": {"ohlcv_list": [[LAUNCH_HOUR, "a", "b", "c", "d", "e"]]}}}
    client = make_client(db, lambda request: json_response(body))
    with pytest.raises(MalformedResponse):
        CoinGeckoOnchain(client).pool_ohlcv(POOL)


def test_ohlcv_rows_are_sorted_and_typed(db: sqlite3.Connection) -> None:
    body = ohlcv_body(LAUNCH_HOUR, buckets=3)
    body["data"]["attributes"]["ohlcv_list"].reverse()
    client = make_client(db, lambda request: json_response(body))
    series = CoinGeckoOnchain(client).pool_ohlcv(POOL)
    assert [c.ts for c in series.candles] == [LAUNCH_HOUR, LAUNCH_HOUR + HOUR, LAUNCH_HOUR + 2 * HOUR]
    assert series.newest_ts == LAUNCH_HOUR + 2 * HOUR


def test_client_error_is_not_retried(db: sqlite3.Connection) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return text_response('{"error":"not found"}', 404)

    client = make_client(db, handler)
    with pytest.raises(RequestRejected) as excinfo:
        CoinGeckoOnchain(client).token_pools(MINT)

    assert len(calls) == 1
    assert excinfo.value.status == 404
    assert len(ledger(db)) == 1


def test_credentials_are_redacted_everywhere(db: sqlite3.Connection) -> None:
    """The key is never in an exception, a ledger row, a cache row, a URL or repr(config)."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return text_response(f'{{"error":"bad key {TEST_API_KEY}"}}', 400)

    client = make_client(db, handler)
    with pytest.raises(RequestRejected) as excinfo:
        CoinGeckoOnchain(client).new_pools()

    assert TEST_API_KEY not in str(excinfo.value)
    assert "***" in str(excinfo.value)

    assert TEST_API_KEY not in repr(client.config)
    assert TEST_API_KEY not in str(client.config)

    for row in ledger(db):
        assert TEST_API_KEY not in (row["error"] or "")
        assert TEST_API_KEY not in row["path"]

    # the key travels only in the header, never in the URL
    assert seen[0].headers["x-cg-pro-api-key"] == TEST_API_KEY
    assert TEST_API_KEY not in str(seen[0].url)

    for row in db.execute("SELECT cache_key, path, params, body FROM http_cache"):
        assert TEST_API_KEY not in (row["body"] or "")
        assert TEST_API_KEY not in (row["params"] or "")
        assert TEST_API_KEY not in row["path"]


def test_accounting_counts_each_attempt(db: sqlite3.Connection) -> None:
    clock = FakeClock()
    sleep = SleepRecorder(clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) < 3:
            return text_response("boom", 500)
        return json_response(FEED_BODY)

    client = make_client(db, handler, clock=clock, sleep=sleep)
    CoinGeckoOnchain(client).new_pools()

    rows = ledger(db)
    assert [r["attempt"] for r in rows] == [1, 2, 3]
    assert [r["http_status"] for r in rows] == [500, 500, 200]
    assert sum(r["credits_assumed"] for r in rows) == 3
    assert all(r["cache_hit"] == 0 for r in rows)
    assert all(r["endpoint"] == "new_pools" for r in rows)


def test_unknown_endpoint_never_reaches_the_network(db: sqlite3.Connection) -> None:
    calls: list[int] = []
    client = make_client(db, lambda request: calls.append(1) or json_response(FEED_BODY))
    with pytest.raises(UnknownEndpoint):
        client.get("trades")
    assert calls == []
