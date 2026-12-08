"""Typed wrappers over the allowlisted endpoints.

These turn a :class:`~backend.sources.client.FetchedResponse` into validated shapes and
nothing more: no token identity, no canonical-pool selection, no metric maths. That keeps the
client reusable by M2 (discovery), M3 (resolution) and M5 (metrics) without inheriting any of
their rules.

A payload that does not have the documented shape raises
:class:`~backend.sources.errors.MalformedResponse` and the cached copy is dropped, so one bad
response cannot poison the cache for its TTL.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.sources.client import CoinGeckoClient, FetchedResponse
from backend.sources.endpoints import (
    feed_params,
    megafilter_params,
    ohlcv_params,
    token_pools_params,
    validate_identifier,
    validate_timeframe,
)
from backend.sources.errors import MalformedResponse


@dataclass(frozen=True)
class Candle:
    """One OHLCV row. ``ts`` is the source clock, in UTC epoch seconds."""

    ts: int
    open: float
    high: float
    low: float
    close: float
    volume_usd: float


@dataclass(frozen=True)
class Page:
    """A list response: raw items plus the API's ``meta`` (pagination hints)."""

    items: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    response: FetchedResponse | None = None


@dataclass(frozen=True)
class Ohlcv:
    """A candle series for one subject and timeframe."""

    candles: list[Candle]
    timeframe: str
    response: FetchedResponse | None = None

    @property
    def newest_ts(self) -> int | None:
        return self.candles[-1].ts if self.candles else None


def _reject(client: CoinGeckoClient, response: FetchedResponse, message: str) -> None:
    client.invalidate(response.cache_key)
    raise MalformedResponse(f"{response.endpoint}: {message}")


def _items(client: CoinGeckoClient, response: FetchedResponse) -> list:
    data = response.body.get("data")
    if not isinstance(data, list):
        _reject(client, response, "'data' is not a list")
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("attributes"), dict):
            _reject(client, response, "item without 'attributes'")
    return data


def _attributes(client: CoinGeckoClient, response: FetchedResponse) -> dict:
    data = response.body.get("data")
    if not isinstance(data, dict):
        _reject(client, response, "'data' is not an object")
    attributes = data.get("attributes")
    if not isinstance(attributes, dict):
        _reject(client, response, "missing 'attributes'")
    return attributes


def _page(client: CoinGeckoClient, response: FetchedResponse) -> Page:
    meta = response.body.get("meta")
    return Page(
        items=_items(client, response),
        meta=meta if isinstance(meta, dict) else {},
        response=response,
    )


class CoinGeckoOnchain:
    """The verified endpoint set, as methods."""

    def __init__(self, client: CoinGeckoClient) -> None:
        self.client = client

    # -- discovery ---------------------------------------------------------
    def new_pools(self, page: int = 1) -> Page:
        return _page(self.client, self.client.get("new_pools", params=feed_params(page)))

    def pools(self, page: int = 1) -> Page:
        return _page(self.client, self.client.get("pools", params=feed_params(page)))

    def trending_pools(self, page: int = 1) -> Page:
        return _page(self.client, self.client.get("trending_pools", params=feed_params(page)))

    def megafilter(self, page: int = 1, sort: str = "pool_created_at_desc") -> Page:
        return _page(
            self.client, self.client.get("megafilter", params=megafilter_params(page, sort))
        )

    # -- pools -------------------------------------------------------------
    def token_pools(self, mint: str, page: int = 1) -> Page:
        validate_identifier(mint, "mint")
        response = self.client.get(
            "token_pools", variables={"mint": mint}, params=token_pools_params(page)
        )
        return _page(self.client, response)

    def pool_detail(self, address: str) -> dict:
        validate_identifier(address, "pool address")
        response = self.client.get(
            "pool_detail",
            variables={"address": address},
            params={"include": "base_token,quote_token,dex"},
        )
        return _attributes(self.client, response)

    # -- series ------------------------------------------------------------
    def token_ohlcv(
        self,
        mint: str,
        timeframe: str = "hour",
        *,
        before_timestamp: int | None = None,
        limit: int = 1000,
        include_empty: bool = True,
    ) -> Ohlcv:
        validate_identifier(mint, "mint")
        validate_timeframe(timeframe)
        response = self.client.get(
            "token_ohlcv",
            variables={"mint": mint, "timeframe": timeframe},
            params=ohlcv_params(
                timeframe=timeframe,
                token=mint,
                before_timestamp=before_timestamp,
                limit=limit,
                include_empty=include_empty,
            ),
        )
        return Ohlcv(candles=_candles(self.client, response), timeframe=timeframe,
                     response=response)

    def pool_ohlcv(
        self,
        address: str,
        timeframe: str = "hour",
        *,
        token: str = "base",
        before_timestamp: int | None = None,
        limit: int = 1000,
        include_empty: bool = True,
    ) -> Ohlcv:
        validate_identifier(address, "pool address")
        validate_timeframe(timeframe)
        response = self.client.get(
            "pool_ohlcv",
            variables={"address": address, "timeframe": timeframe},
            params=ohlcv_params(
                timeframe=timeframe,
                token=token,
                before_timestamp=before_timestamp,
                limit=limit,
                include_empty=include_empty,
            ),
        )
        return Ohlcv(candles=_candles(self.client, response), timeframe=timeframe,
                     response=response)


def _candles(client: CoinGeckoClient, response: FetchedResponse) -> list[Candle]:
    rows = _attributes(client, response).get("ohlcv_list")
    if not isinstance(rows, list):
        _reject(client, response, "missing 'ohlcv_list'")
    candles: list[Candle] = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            _reject(client, response, "OHLCV row is not [ts,o,h,l,c,v]")
        try:
            candles.append(
                Candle(
                    ts=int(row[0]),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume_usd=float(row[5]),
                )
            )
        except (TypeError, ValueError):
            _reject(client, response, "OHLCV row has non-numeric values")
    candles.sort(key=lambda c: c.ts)
    return candles
