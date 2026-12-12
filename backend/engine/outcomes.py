"""P4 — historical outcome benchmarking, as pure functions.

The formula is the one the cohort engine already uses. What P4 adds is a **per-metric** view of it:
price change at four horizons, maximum drawdown, intraday range, volatility and time to peak.

Three rules keep a comparison honest:

* **One metric, one window.** A benchmark entry names exactly one ``metric`` and one ``horizon``.
  A 24-hour range is never compared with a 7-day drawdown, and two windows are never pooled.
* **Comparable stages only.** The peer ladder is the Phase 2 ladder: exact launch day and DEX and
  quote class, then widening to the launch week and month. A peer enters only when its own value for
  that same window is ``COMPUTED``, so it has lived through the whole window.
* **No comparison is invented.** Below 20 COMPUTED peers there is no percentile and no quartile.
  A subject with no measured value is ``UNAVAILABLE``, never a zero. The subject is removed from its
  own cohort before any count is taken.

A percentile is a position in a historical distribution. It is not a forecast and not a score.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.engine.cohorts import (
    COMPUTED,
    Observation,
    choose_rung,
    evaluate,
    ladder,
    peers_required,
)

HOUR = 3600
DAY = 86400

UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class OutcomeSpec:
    """One benchmark: a stored metric at one horizon, with the text a reader needs."""

    key: str
    metric: str
    horizon: str
    label: str
    unit: str
    window_seconds: int
    stage: str

    @property
    def cohort_horizon(self) -> str:
        """The horizon the ladder and its sample gate run on.

        Price horizons keep their own name so the 7d rule stays identical to M6. The other
        metrics use the metric name, which is also a fixed, single window.
        """
        return self.horizon if self.metric == "price_change" else self.metric


#: Order matters: the API and the page show the same sequence.
OUTCOME_SPECS = (
    OutcomeSpec("price_1h", "price_change", "1h", "Price change, 1h", "ratio", HOUR, "first hour"),
    OutcomeSpec("price_6h", "price_change", "6h", "Price change, 6h", "ratio", 6 * HOUR, "first 6 hours"),
    OutcomeSpec("price_24h", "price_change", "24h", "Price change, 24h", "ratio", DAY, "first day"),
    OutcomeSpec("price_7d", "price_change", "7d", "Price change, 7d", "ratio", 7 * DAY, "first week"),
    OutcomeSpec(
        "intraday_range",
        "intraday_range",
        "",
        "Intraday range, first day",
        "ratio",
        DAY,
        "first day",
    ),
    OutcomeSpec(
        "max_drawdown",
        "max_drawdown",
        "",
        "Maximum drawdown, first week",
        "ratio",
        7 * DAY,
        "first week",
    ),
    OutcomeSpec(
        "volatility",
        "volatility",
        "",
        "Volatility, first day",
        "ratio",
        DAY,
        "first day",
    ),
    OutcomeSpec(
        "time_to_peak",
        "time_to_peak",
        "",
        "Time to peak, first week",
        "seconds",
        7 * DAY,
        "first week",
    ),
)

SPECS_BY_KEY: dict[str, OutcomeSpec] = {spec.key: spec for spec in OUTCOME_SPECS}

#: ``(metric, horizon)`` pairs P4 reads from the database.
METRIC_KEYS: tuple[tuple[str, str], ...] = tuple(
    (spec.metric, spec.horizon) for spec in OUTCOME_SPECS
)


def _empty(spec: OutcomeSpec) -> dict:
    return {
        "key": spec.key,
        "metric": spec.metric,
        "horizon": spec.horizon,
        "label": spec.label,
        "unit": spec.unit,
        "window_seconds": spec.window_seconds,
        "stage": spec.stage,
        "status": UNAVAILABLE,
        "subject_status": "MISSING",
        "value": None,
        "percentile": None,
        "level": None,
        "cell_key": None,
        "window_start": None,
        "window_end": None,
        "n_peers": 0,
        "n_computed": 0,
        "peers_required": peers_required(spec.cohort_horizon),
        "peer_coverage": None,
        "p25": None,
        "p50": None,
        "p75": None,
        "p90": None,
        "min_value": None,
        "max_value": None,
        "excluded_by_status": {},
        "coverage_note": "",
    }


def benchmark(
    spec: OutcomeSpec,
    *,
    subject: dict,
    subject_row: dict | None,
    observations: list[Observation],
) -> dict:
    """Rank one subject on one metric, or explain why there is no ranking.

    ``subject_row`` is the subject's own ``metric`` row (``status``, ``value``). ``observations``
    are every eligible token's rows for this metric and horizon, the subject included; the cohort
    functions remove it.
    """
    entry = _empty(spec)
    status = "MISSING" if subject_row is None else str(subject_row["status"])
    value = None if subject_row is None else subject_row["value"]
    entry["subject_status"] = status

    if status != COMPUTED or value is None:
        if status == "MISSING":
            entry["coverage_note"] = (
                f"no {spec.label.lower()} observation exists for this token yet"
            )
        else:
            entry["coverage_note"] = (
                f"this token has no measured {spec.label.lower()}: status {status}"
            )
        return entry

    entry["value"] = float(value)
    rungs = ladder(
        spec.cohort_horizon,
        subject["launch_day"],
        subject["dex"],
        subject["quote_class"],
    )
    criteria, peer_rows = choose_rung(rungs, observations, subject_mint=subject["mint"])
    result = evaluate(float(value), peer_rows, horizon=spec.cohort_horizon)

    entry.update(
        {
            "status": result.status,
            "level": criteria.level,
            "cell_key": criteria.cell_key,
            "window_start": criteria.window_start,
            "window_end": criteria.window_end,
            "n_peers": result.n_peers,
            "n_computed": result.n_computed,
            "peers_required": result.peers_required,
            "peer_coverage": (
                result.n_computed / result.n_peers if result.n_peers else None
            ),
            "excluded_by_status": result.excluded_by_status,
        }
    )

    if result.status == COMPUTED and result.benchmark is not None:
        entry.update(
            {
                "percentile": result.percentile,
                "p25": result.benchmark.p25,
                "p50": result.benchmark.p50,
                "p75": result.benchmark.p75,
                "p90": result.benchmark.p90,
                "min_value": result.benchmark.min_value,
                "max_value": result.benchmark.max_value,
            }
        )
        entry["coverage_note"] = (
            f"ranked against {result.n_computed} measured of {result.n_peers} comparable "
            f"launches ({criteria.level.lower()} cohort, {criteria.describes()})"
        )
    else:
        needed = result.peers_required
        entry["coverage_note"] = (
            f"{result.n_computed} measured of {result.n_peers} comparable launches; "
            f"{needed} measured peers are needed before a percentile is shown"
        )
    return entry


def build_block(
    *,
    subject: dict | None,
    subject_rows: list[dict],
    observations: dict[tuple[str, str], list[Observation]],
    reason: str | None = None,
) -> dict:
    """Every benchmark entry for one token.

    ``subject_rows`` are the token's own metric rows. ``reason`` explains a missing cohort
    (for example, no canonical pool), in which case no peer query can be formed.
    """
    by_key = {(row["metric"], row["horizon"]): row for row in subject_rows}
    entries: list[dict] = []

    for spec in OUTCOME_SPECS:
        if subject is None:
            entry = _empty(spec)
            entry["coverage_note"] = reason or "this token cannot be placed in a cohort"
            entries.append(entry)
            continue
        entry = benchmark(
            spec,
            subject=subject,
            subject_row=by_key.get((spec.metric, spec.horizon)),
            observations=observations.get((spec.metric, spec.horizon), []),
        )
        entries.append(entry)

    return {
        "available": any(entry["status"] == COMPUTED for entry in entries),
        "benchmarks": entries,
        "note": (
            "historical comparison at the same stage; descriptive only, not a forecast and not "
            "a score"
        ),
    }
