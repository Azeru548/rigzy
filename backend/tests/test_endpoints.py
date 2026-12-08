"""The allowlist: paths, verified parameters and the no-literal-path rule (AC15)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.sources import endpoints as ep
from backend.sources.endpoints import (
    ALLOWED_TIMEFRAMES,
    ENDPOINTS,
    InvalidIdentifier,
    build_path,
    feed_params,
    megafilter_params,
    ohlcv_params,
    token_pools_params,
    validate_identifier,
    validate_timeframe,
)
from backend.sources.errors import SourceError, UnknownEndpoint
from backend.tests.helpers import MINT, POOL

BACKEND = Path(__file__).resolve().parents[1]


def test_allowlist_is_exactly_the_verified_set() -> None:
    assert set(ENDPOINTS) == {
        "new_pools",
        "pools",
        "trending_pools",
        "megafilter",
        "token_pools",
        "pool_detail",
        "token_ohlcv",
        "pool_ohlcv",
    }


def test_paths_match_the_phase_0_and_phase_1_calls() -> None:
    assert build_path("new_pools") == "networks/solana/new_pools"
    assert build_path("pools") == "networks/solana/pools"
    assert build_path("trending_pools") == "networks/solana/trending_pools"
    assert build_path("megafilter") == "pools/megafilter"
    assert build_path("token_pools", {"mint": MINT}) == f"networks/solana/tokens/{MINT}/pools"
    assert build_path("pool_detail", {"address": POOL}) == f"networks/solana/pools/{POOL}"
    assert (
        build_path("token_ohlcv", {"mint": MINT, "timeframe": "hour"})
        == f"networks/solana/tokens/{MINT}/ohlcv/hour"
    )
    assert (
        build_path("pool_ohlcv", {"address": POOL, "timeframe": "day"})
        == f"networks/solana/pools/{POOL}/ohlcv/day"
    )


def test_unknown_endpoint_is_refused() -> None:
    with pytest.raises(UnknownEndpoint):
        build_path("trades")
    with pytest.raises(UnknownEndpoint):
        build_path("liquidity_events")


def test_missing_variable_is_refused() -> None:
    with pytest.raises(SourceError):
        build_path("pool_ohlcv", {"timeframe": "hour"})


def test_list_feed_params_are_the_phase_1_params() -> None:
    assert feed_params(2) == {"page": "2", "include": "base_token,quote_token,dex"}
    assert token_pools_params(3) == {"page": "3", "include": "base_token,quote_token,dex"}


def test_megafilter_params_are_the_verified_params() -> None:
    params = megafilter_params(1)
    assert params == {
        "networks": "solana",
        "page": "1",
        "sort": "pool_created_at_desc",
        "include": "base_token,quote_token,dex",
    }


def test_ohlcv_params_match_the_phase_0_call() -> None:
    params = ohlcv_params(timeframe="hour", token="base", before_timestamp=1764802800)
    assert params == {
        "aggregate": "1",
        "limit": "1000",
        "currency": "usd",
        "token": "base",
        "include_empty_intervals": "true",
        "before_timestamp": "1764802800",
    }


def test_ohlcv_omits_before_timestamp_when_absent() -> None:
    params = ohlcv_params(timeframe="day", token=MINT)
    assert "before_timestamp" not in params
    assert params["limit"] == "1000"


def test_ohlcv_window_limits() -> None:
    assert ohlcv_params(timeframe="hour", token="base", limit=10)["limit"] == "10"
    with pytest.raises(SourceError):
        ohlcv_params(timeframe="hour", token="base", limit=0)
    with pytest.raises(SourceError):
        ohlcv_params(timeframe="hour", token="base", limit=5000)


def test_only_hour_and_day_are_allowlisted() -> None:
    assert ALLOWED_TIMEFRAMES == ("hour", "day")
    for timeframe in ("minute", "second", "week"):
        with pytest.raises(SourceError):
            validate_timeframe(timeframe)


def test_identifiers_are_validated_before_use() -> None:
    assert validate_identifier(MINT, "mint") == MINT
    for bad in ("", "0OIl", "not a mint", MINT + "x" * 10, 123):
        with pytest.raises(InvalidIdentifier):
            validate_identifier(bad, "mint")


def test_no_source_path_literals_outside_the_allowlist_module() -> None:
    """AC15: no module other than ``endpoints.py`` may contain a source path literal."""
    pattern = re.compile(r"(networks/solana|/ohlcv/|pools/megafilter)")
    offenders = []
    for path in BACKEND.rglob("*.py"):
        if path.name == "endpoints.py" or "tests" in path.parts:
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(BACKEND)))
    assert offenders == []


def test_client_and_wrappers_only_use_allowlisted_keys() -> None:
    """Every endpoint string used in code must be a key of ``ENDPOINTS``."""
    literal = re.compile(r'client\.get\(\s*"([a-z_]+)"')
    used = set(literal.findall((BACKEND / "sources" / "coingecko.py").read_text(encoding="utf-8")))
    assert used <= set(ENDPOINTS)
    assert used, "no endpoint usage found — the scan is broken"


def test_endpoints_module_does_not_import_the_client() -> None:
    """The allowlist must stay dependency-free so tests can import it in isolation."""
    source = ep.__dict__
    assert "CoinGeckoClient" not in source
