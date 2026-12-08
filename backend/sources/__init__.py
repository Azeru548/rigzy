"""Source clients for the CoinGecko Onchain API.

``endpoints`` is the only module allowed to contain source path literals;
``client`` implements transport, throttling, retries, the ledger and the cache;
``coingecko`` exposes the verified endpoints as typed wrappers.
"""

from __future__ import annotations

from .errors import (
    AuthError,
    BudgetExhausted,
    MalformedResponse,
    MissingApiKey,
    RateLimited,
    RequestRejected,
    ServerError,
    SourceError,
    TransportFailure,
    UnknownEndpoint,
)

__all__ = [
    "AuthError",
    "BudgetExhausted",
    "MalformedResponse",
    "MissingApiKey",
    "RateLimited",
    "RequestRejected",
    "ServerError",
    "SourceError",
    "TransportFailure",
    "UnknownEndpoint",
]
