"""On-demand discovery: endpoint wiring against the real app and a mocked provider.

The provider transport is mocked (no network, no key), but the client, budgets, ledger,
jobs, database and routes are all real.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.tests.helpers import add_run
from backend.tests.httping import FakeClock, json_response, make_client
from backend.tests.test_observe import Feeds
from backend.tests.test_resolve import tp_body, tp_item, addr

NOW = int(datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc).timestamp())
LAUNCH = int(datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc).timestamp())
BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
BONK_POOL = addr("bonk-launch")
UNKNOWN = "DezXAZ8z7PnrnRJjz3wXBoRgixCa1nZx5tWzZ5qfY"


def _handler(feeds: Feeds, pages: dict, calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/tokens/" in path and path.endswith("/pools"):
            mint = path.split("/tokens/")[1].split("/")[0]
            page = int(request.url.params.get("page", "1"))
            calls.append((mint, page))
            value = pages.get((mint, page))
            if value is None:
                return json_response({"data": [], "meta": {}})
            if isinstance(value, httpx.Response):
                return value
            return json_response(value)
        return feeds.handler(request)
    return handler


def _app_with_provider(tmp_path: Path, file_db, pages: dict, feeds: Feeds, calls: list, monkeypatch=None, **client_kwargs):
    """Patch the client factory the route uses, so tests inject the mock transport."""
    import backend.api.routes_tokens as routes

    real_factory = routes.CoinGeckoClient

    def factory(config, conn):
        return make_client(conn, _handler(feeds, pages, calls),
                           clock=FakeClock(NOW), **client_kwargs)

    routes.CoinGeckoClient = factory  # type: ignore[misc]
    if monkeypatch is not None:
        monkeypatch.setenv("COINGECKO_API_KEY", "test-key")
    app = create_app(tmp_path / "rigzy.db")
    return app, routes, real_factory


def test_bonk_mint_resolves_end_to_end(tmp_path: Path, file_db: sqlite3.Connection, monkeypatch):
    add_run(file_db)
    pages = {(BONK, 1): tp_body([tp_item(BONK_POOL, created_ts=LAUNCH, mint=BONK, base_symbol="BONK")])}
    feeds = Feeds(launch=LAUNCH, now=NOW)
    calls: list = []
    app, routes, real = _app_with_provider(tmp_path, file_db, pages, feeds, calls, monkeypatch)
    try:
        with TestClient(app) as client:
            get_missing = client.get(f"/api/tokens/{BONK}")
            assert get_missing.status_code == 404
            resolved = client.post(f"/api/tokens/{BONK}/resolve")
            assert resolved.status_code == 200, resolved.text
            body = resolved.json()
            assert body["status"] in ("resolved", "resolved_incomplete")
            assert body["observed"] is True
            assert body["canonical_pool"] == BONK_POOL
            assert body["provider_requests"] >= 1
            detail = client.get(f"/api/tokens/{BONK}")
            assert detail.status_code == 200
            assert detail.json()["token"]["symbol"] == "BONK"
            metrics = client.get(f"/api/tokens/{BONK}/metrics")
            assert metrics.status_code == 200
            statuses = {metrics.json()["price_change"]["horizons"][h]["status"] for h in ("1h",)}
            assert "COMPUTED" in statuses
    finally:
        routes.CoinGeckoClient = real


def test_invalid_mint_is_rejected(tmp_path: Path, file_db: sqlite3.Connection):
    add_run(file_db)
    app = create_app(tmp_path / "rigzy.db")
    with TestClient(app) as client:
        response = client.post("/api/tokens/not-a-mint/resolve")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_MINT"


def test_unknown_mint_without_pools_is_honest(tmp_path: Path, file_db: sqlite3.Connection, monkeypatch):
    add_run(file_db)
    feeds = Feeds(launch=LAUNCH, now=NOW)
    calls: list = []
    app, routes, real = _app_with_provider(tmp_path, file_db, {}, feeds, calls, monkeypatch)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/tokens/{UNKNOWN}/resolve")
            assert response.status_code == 200
            body = response.json()
            assert body["observed"] is False
            assert body["status"] == "no_pools"
            assert file_db.execute(
                "SELECT COUNT(*) FROM token WHERE mint = ?", (UNKNOWN,)
            ).fetchone()[0] == 0
            assert client.get(f"/api/tokens/{UNKNOWN}").status_code == 404
    finally:
        routes.CoinGeckoClient = real


def test_budget_exhausted_is_reported_not_fabricated(tmp_path: Path, file_db: sqlite3.Connection, monkeypatch):
    add_run(file_db)
    pages = {(BONK, 1): tp_body([tp_item(BONK_POOL, created_ts=LAUNCH, mint=BONK, base_symbol="BONK")])}
    feeds = Feeds(launch=LAUNCH, now=NOW)
    calls: list = []
    app, routes, real = _app_with_provider(tmp_path, file_db, pages, feeds, calls, monkeypatch, hour_cap=0, day_cap=0)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/tokens/{BONK}/resolve")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "budget_exhausted"
            assert response.json()["observed"] is False
    finally:
        routes.CoinGeckoClient = real


def test_insufficient_history_yields_honest_statuses_only(tmp_path: Path, file_db: sqlite3.Connection, monkeypatch):
    add_run(file_db)
    pages = {(BONK, 1): tp_body([tp_item(BONK_POOL, created_ts=LAUNCH, mint=BONK, base_symbol="BONK")])}
    feeds = Feeds(launch=LAUNCH, now=NOW)
    feeds.overrides[f"networks/solana/tokens/{BONK}/ohlcv/hour"] = lambda: json_response({"error": "no"}, 400)
    calls: list = []
    app, routes, real = _app_with_provider(tmp_path, file_db, pages, feeds, calls, monkeypatch)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/tokens/{BONK}/resolve")
            assert response.json()["observed"] is True
            metrics = client.get(f"/api/tokens/{BONK}/metrics").json()
            for block in (metrics["price_change"]["horizons"].values(),):
                for metric in block:
                    assert metric["status"] != "COMPUTED" or metric["value"] is not None
    finally:
        routes.CoinGeckoClient = real
