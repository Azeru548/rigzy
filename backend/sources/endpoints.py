"""The verified endpoint allowlist — the only place source paths exist.

Every path here was exercised in Phase 0, Phase 1 or the Phase 2 pre-build
(spec §3). Nothing else may be called: ``build_path`` is the only way to obtain a
URL path, and it refuses a key that is not in ``ENDPOINTS``.

Parameter sets are copied from the Phase 0/1 harnesses, not re-invented:

* list feeds and ``tokens/{mint}/pools``: ``page`` + ``include=base_token,quote_token,dex``
* ``pools/megafilter``: ``networks=solana``, ``sort=pool_created_at_desc``, ``page``, ``include``
* OHLCV: ``aggregate=1``, ``limit``, ``currency=usd``, ``token``, ``before_timestamp``,
  ``include_empty_intervals=true``

Note on ``megafilter``: the spec's table lists ``/pools/megafilter`` and that is the path the
Phase 1 probes called successfully; the architecture sketch wrote it as
``networks/solana/pools/megafilter``. The verified path wins here.
"""

from __future__ import annotations

import re
from typing import Mapping

from .errors import SourceError, UnknownEndpoint

ENDPOINTS: Mapping[str, str] = {
    "new_pools": "networks/solana/new_pools",
    "pools": "networks/solana/pools",
    "trending_pools": "networks/solana/trending_pools",
    "megafilter": "pools/megafilter",
    "token_pools": "networks/solana/tokens/{mint}/pools",
    "pool_detail": "networks/solana/pools/{address}",
    "token_ohlcv": "networks/solana/tokens/{mint}/ohlcv/{timeframe}",
    "pool_ohlcv": "networks/solana/pools/{address}/ohlcv/{timeframe}",
}

#: Only these two granularities were verified. Minute/second are out of scope (spec §1.2).
ALLOWED_TIMEFRAMES = ("hour", "day")

#: The only fee currency the MVP uses.
CURRENCY = "usd"

#: Page size is fixed by the API; ``limit`` is the documented maximum.
MAX_OHLCV_LIMIT = 1000

INCLUDE = "base_token,quote_token,dex"

_BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


class InvalidIdentifier(SourceError):
    """A mint or pool address is not a base58 Solana identifier."""


def build_path(endpoint: str, variables: Mapping[str, str] | None = None) -> str:
    """Resolve an allowlisted endpoint into a path. Unknown keys are refused."""
    try:
        template = ENDPOINTS[endpoint]
    except KeyError:
        raise UnknownEndpoint(f"endpoint {endpoint!r} is not in the allowlist") from None
    try:
        return template.format(**(variables or {}))
    except KeyError as exc:
        raise SourceError(f"endpoint {endpoint!r} needs variable {exc.args[0]!r}") from None


def validate_identifier(value: str, field: str) -> str:
    """Validate a mint/pool address before it can reach a path (architecture §10)."""
    if not isinstance(value, str) or not _BASE58.match(value):
        raise InvalidIdentifier(f"{field} is not a base58 Solana identifier")
    return value


def validate_timeframe(timeframe: str) -> str:
    if timeframe not in ALLOWED_TIMEFRAMES:
        raise SourceError(f"timeframe {timeframe!r} is not allowlisted ({ALLOWED_TIMEFRAMES})")
    return timeframe


def feed_params(page: int) -> dict[str, str]:
    return {"page": str(page), "include": INCLUDE}


def megafilter_params(page: int, sort: str = "pool_created_at_desc") -> dict[str, str]:
    return {
        "networks": "solana",
        "page": str(page),
        "sort": sort,
        "include": INCLUDE,
    }


def token_pools_params(page: int) -> dict[str, str]:
    return {"page": str(page), "include": INCLUDE}


def ohlcv_params(
    *,
    timeframe: str,
    token: str,
    before_timestamp: int | None = None,
    limit: int = MAX_OHLCV_LIMIT,
    include_empty: bool = True,
) -> dict[str, str]:
    """OHLCV query parameters exactly as the Phase 0/1 harnesses sent them.

    ``before_timestamp`` is omitted when ``None``; the client never computes a future
    timestamp — callers pass ``min(target, now)`` (Phase 1 bug fix, spec §5.1).
    """
    validate_timeframe(timeframe)
    if not 1 <= int(limit) <= MAX_OHLCV_LIMIT:
        raise SourceError(f"limit must be 1..{MAX_OHLCV_LIMIT}, got {limit}")
    params = {
        "aggregate": "1",
        "limit": str(int(limit)),
        "currency": CURRENCY,
        "token": token,
        "include_empty_intervals": "true" if include_empty else "false",
    }
    if before_timestamp is not None:
        params["before_timestamp"] = str(int(before_timestamp))
    return params
