"""M3 — canonical launch-pool selection (pure, no I/O).

The rule is Phase 1 §4.4, and it is deliberately boring:

1. earliest ``pool_created_at`` wins;
2. a tie on the timestamp goes to the higher 24h volume (the busier venue is the real one);
3. a tie on both goes to the lexicographically smallest pool address (stability).

Nothing here looks at a symbol, an index in a response, or "the first pool we saw". A pool list
is unordered as far as this module is concerned, which is why the selection is stable when the API
returns the same pools in a different order.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Pools created within this window of the launch pool belong to the same launch event.
SIBLING_WINDOW = 24 * 3600


@dataclass(frozen=True)
class PoolCandidate:
    """The three facts canonical selection needs. ``created_ts`` is the source clock."""

    address: str
    created_ts: int | None
    volume_h24: float | None = None


def _volume_key(pool: PoolCandidate) -> tuple[int, float]:
    """Sort key for volume, descending. An unknown volume ranks below a measured zero."""
    if pool.volume_h24 is None:
        return (1, 0.0)
    return (0, -pool.volume_h24)


def select_canonical(pools: list[PoolCandidate]) -> PoolCandidate | None:
    """Return the launch pool, or ``None`` when no pool has a creation timestamp.

    A pool without ``created_ts`` cannot be ordered and is never chosen — guessing would let an
    unknown-age market become a launch.
    """
    dated = [pool for pool in pools if pool.created_ts is not None]
    if not dated:
        return None
    return min(dated, key=lambda pool: (pool.created_ts, _volume_key(pool), pool.address))


def relation_for(created_ts: int, launch_ts: int) -> str:
    """``sibling`` | ``expansion`` for a non-canonical pool of a resolved mint.

    ``sibling`` includes the 24h boundary: a pool created exactly one day after the launch pool
    still belongs to the same launch event (Phase 1 §4.4).
    """
    if created_ts <= launch_ts:
        return "expansion"
    if created_ts - launch_ts <= SIBLING_WINDOW:
        return "sibling"
    return "expansion"


def relation_reason(relation: str) -> str | None:
    """The audit string stored in ``pool.relation_reason``."""
    return {
        "canonical": "earliest_created",
        "sibling": "delta<=24h",
        "expansion": "delta>24h",
    }.get(relation)


def classify_relations(
    pools: list[PoolCandidate], canonical: PoolCandidate
) -> dict[str, str]:
    """Map every dated pool address to its relation, with the selected pool forced canonical.

    A pool sharing the canonical timestamp is *not* automatically canonical: only the selected
    pool is, and the other is an expansion record at the same instant (it cannot be a sibling of
    something that started at the same time). Every pool stays a market record either way.
    """
    assert canonical.created_ts is not None
    relations: dict[str, str] = {}
    for pool in pools:
        if pool.created_ts is None:
            continue
        if pool.address == canonical.address:
            relations[pool.address] = "canonical"
        elif pool.created_ts <= canonical.created_ts:
            relations[pool.address] = "expansion"
        else:
            relations[pool.address] = relation_for(pool.created_ts, canonical.created_ts)
    return relations


__all__ = [
    "SIBLING_WINDOW",
    "PoolCandidate",
    "select_canonical",
    "relation_for",
    "relation_reason",
    "classify_relations",
]
