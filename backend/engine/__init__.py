"""Pure computation: launch-relative metrics over already-acquired candle series.

Nothing here touches the network, the clock or the database. A job hands in candles and an
``now`` instant, and gets back a status plus a number (or an explicit reason there is none).
"""

from backend.engine.metrics import (
    Component,
    MetricResult,
    ObservedCandle,
    day_floor,
    entry_bucket_partial,
    hour_floor,
    inactivity_24h,
    price_change,
    series_mismatch,
    volume_decay,
)

__all__ = [
    "Component",
    "MetricResult",
    "ObservedCandle",
    "day_floor",
    "entry_bucket_partial",
    "hour_floor",
    "inactivity_24h",
    "price_change",
    "series_mismatch",
    "volume_decay",
]
