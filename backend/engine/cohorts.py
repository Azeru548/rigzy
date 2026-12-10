"""M6 — cohort construction and benchmark statistics (Phase 2 §6, §7.5), as pure functions.

A cohort answer is only defensible if three things are true, and this module exists to make each
one structural rather than a convention:

* **Only comparable launches are compared.** Peers share the cell key
  ``horizon|launch_day|dex|quote_class``; the widening ladder is explicit, ordered and reported,
  so a caller can always say what the subject was measured against.
* **Only observed numbers enter a distribution.** A peer enters only when its metric is
  ``COMPUTED``. ``GAP``, ``UNAVAILABLE`` and ``NOT_YET_ELAPSED`` peers are counted in
  ``excluded_by_status`` and never imputed, and a missing peer is never a zero.
* **Small samples are not published.** Below the Phase 2 minimums the result is
  ``INSUFFICIENT_SAMPLE`` (or ``ACCUMULATING`` for 7d) with no percentile and no quartiles.

Age equivalence comes from two things working together: every peer launched on the same UTC day
(the cell's ``launch_day``), and every price metric is measured at exactly ``t0 + horizon`` (§7.2).
The subject's current age bucket is recorded on the snapshot for reporting, but it is not an extra
matching key: bucket edges would split a valid single-day cohort.

Timestamps are UTC epoch seconds; days are ``'YYYY-MM-DD'`` strings, which sort chronologically.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

HOUR = 3600
DAY = 86400

#: Horizons that have a published cohort benchmark (spec §6.1).
COHORT_HORIZONS: tuple[str, ...] = ("1h", "6h", "24h", "7d")

#: Below this many COMPUTED peers no percentile is shown (spec §6.3, AC9).
MIN_PERCENTILE_PEERS = 20

#: Below this many COMPUTED peers no peer median is shown (spec §6.3).
MIN_MEDIAN_PEERS = 10

#: 7d additionally needs this many peers before it stops "accumulating" (spec §6.3, §6.4).
MIN_7D_PEERS = 20

#: The age buckets of spec §6.1, plus the overflow label used for subjects older than 30 days.
AGE_BUCKETS: tuple[tuple[str, int], ...] = (
    ("<1h", HOUR),
    ("1-6h", 6 * HOUR),
    ("6-24h", DAY),
    ("1-3d", 3 * DAY),
    ("3-7d", 7 * DAY),
    ("7-30d", 30 * DAY),
)

OVERFLOW_AGE_BUCKET = ">30d"

#: Ladder levels, strongest first (spec §6.2).
LEVELS: tuple[str, ...] = ("EXACT", "DROP_DEX", "DROP_QUOTE", "WEEK", "MONTH")

COMPUTED = "COMPUTED"
INSUFFICIENT_SAMPLE = "INSUFFICIENT_SAMPLE"
ACCUMULATING = "ACCUMULATING"

#: The dropped dimension marker in a cell key (data model §4.8).
ANY = "*"


def age_bucket(age_seconds: float) -> str:
    """The §6.1 bucket for a token's current age, in seconds."""
    if age_seconds < 0:
        raise ValueError("age cannot be negative")
    for label, limit in AGE_BUCKETS:
        if age_seconds < limit:
            return label
    return OVERFLOW_AGE_BUCKET


def peers_required(horizon: str) -> int:
    """The minimum peer count for a published benchmark at ``horizon``."""
    return MIN_7D_PEERS if horizon == "7d" else MIN_PERCENTILE_PEERS


def week_start(day: str) -> str:
    """The UTC Monday of the week containing ``day`` (spec §6.2 step 4)."""
    value = date.fromisoformat(day)
    return (value - timedelta(days=value.weekday())).isoformat()


def month_start(day: str) -> str:
    """The first day of the calendar month containing ``day`` (spec §6.2 step 5)."""
    value = date.fromisoformat(day)
    return value.replace(day=1).isoformat()


def month_end(day: str) -> str:
    """The last day of the calendar month containing ``day``."""
    value = date.fromisoformat(day)
    if value.month == 12:
        first_next = date(value.year + 1, 1, 1)
    else:
        first_next = date(value.year, value.month + 1, 1)
    return (first_next - timedelta(days=1)).isoformat()


@dataclass(frozen=True)
class Criteria:
    """One rung of the ladder: the cell a subject is compared in."""

    horizon: str
    level: str
    launch_day: str
    dex: str
    quote_class: str
    window_start: str
    window_end: str

    @property
    def cell_key(self) -> str:
        return f"{self.horizon}|{self.launch_day}|{self.dex}|{self.quote_class}"

    @property
    def widened_fields(self) -> tuple[str, ...]:
        fields: list[str] = []
        if self.dex == ANY:
            fields.append("dex")
        if self.quote_class == ANY:
            fields.append("quote_class")
        if self.window_start != self.window_end:
            fields.append("window")
        return tuple(fields)

    def describes(self) -> str:
        bits = [f"launches {self.window_start}" if self.window_start == self.window_end
                else f"launches {self.window_start}..{self.window_end}"]
        bits.append(self.dex if self.dex != ANY else "any dex")
        bits.append(
            f"{self.quote_class}-quoted" if self.quote_class != ANY else "any quote asset"
        )
        return " · ".join(bits)


def ladder(horizon: str, launch_day: str, dex: str, quote_class: str) -> tuple[Criteria, ...]:
    """The §6.2 widening ladder for one subject, strongest rung first.

    The rungs are fixed, so the same subject evaluated twice always produces the same sequence —
    which is what makes a stored snapshot reproducible.
    """
    week = week_start(launch_day)
    month = month_start(launch_day)
    return (
        Criteria(horizon, "EXACT", launch_day, dex, quote_class, launch_day, launch_day),
        Criteria(horizon, "DROP_DEX", launch_day, ANY, quote_class, launch_day, launch_day),
        Criteria(horizon, "DROP_QUOTE", launch_day, ANY, ANY, launch_day, launch_day),
        Criteria(
            horizon, "WEEK", week, ANY, ANY, week,
            (date.fromisoformat(week) + timedelta(days=6)).isoformat(),
        ),
        Criteria(horizon, "MONTH", month, ANY, ANY, month, month_end(launch_day)),
    )


@dataclass(frozen=True)
class Observation:
    """One token's metric row at one horizon, as the cell sees it."""

    mint: str
    launch_day: str
    dex: str
    quote_class: str
    status: str
    value: float | None = None


def matches(criteria: Criteria, observation: Observation) -> bool:
    """True when ``observation`` belongs to the cell the criteria describe."""
    if not criteria.window_start <= observation.launch_day <= criteria.window_end:
        return False
    if criteria.dex != ANY and observation.dex != criteria.dex:
        return False
    if criteria.quote_class != ANY and observation.quote_class != criteria.quote_class:
        return False
    return True


def cell_members(criteria: Criteria, observations: list[Observation]) -> list[Observation]:
    """Every observation in the cell, the subject included (``cohort_cell`` scope)."""
    return [o for o in observations if matches(criteria, o)]


def peers(
    criteria: Criteria, observations: list[Observation], *, subject_mint: str
) -> list[Observation]:
    """Every observation in the cell except the subject's own (§7.5 self-exclusion)."""
    return [o for o in observations if o.mint != subject_mint and matches(criteria, o)]


def computed_values(observations: list[Observation]) -> list[float]:
    """Values that may enter a distribution: ``COMPUTED`` rows with a value, nothing else."""
    return [
        float(o.value)
        for o in observations
        if o.status == COMPUTED and o.value is not None
    ]


def excluded_by_status(observations: list[Observation]) -> dict[str, int]:
    """Peer statuses that were kept out of the distribution (spec §7.5, §3.2)."""
    counts: dict[str, int] = {}
    for observation in observations:
        if observation.status == COMPUTED and observation.value is not None:
            continue
        label = observation.status or "MISSING"
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def quantile(sorted_values: list[float], q: float) -> float:
    """Quantile by linear interpolation between order statistics (Hyndman–Fan type 7).

    Deterministic for any input order once the values are sorted, needs no numpy, and matches
    the common statistical convention. ``p50`` of an even-length vector is the mean of the two
    middle values, which is what a reader expects from "median".
    """
    if not sorted_values:
        raise ValueError("quantile of an empty sample")
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be between 0 and 1")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return float(
        sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * weight
    )


@dataclass(frozen=True)
class Benchmark:
    """The distribution of a set of COMPUTED values."""

    p25: float
    p50: float
    p75: float
    p90: float
    min_value: float
    max_value: float

    @classmethod
    def from_values(cls, values: list[float]) -> "Benchmark":
        ordered = sorted(values)
        return cls(
            p25=quantile(ordered, 0.25),
            p50=quantile(ordered, 0.50),
            p75=quantile(ordered, 0.75),
            p90=quantile(ordered, 0.90),
            min_value=float(ordered[0]),
            max_value=float(ordered[-1]),
        )


@dataclass(frozen=True)
class CohortResult:
    """The benchmark for one subject at one horizon, or the honest reason there is none."""

    status: str
    n_peers: int
    n_computed: int
    peers_required: int
    percentile: float | None = None
    rank_less: int | None = None
    rank_equal: int | None = None
    benchmark: Benchmark | None = None
    excluded_by_status: dict[str, int] = field(default_factory=dict)

    @property
    def computed(self) -> bool:
        return self.status == COMPUTED

    @property
    def median_available(self) -> bool:
        """SPEC §6.3 also gates the median at 10 peers.

        ``cohort_cell`` may store quartiles only on a ``COMPUTED`` cell (I8), and a cell is
        ``COMPUTED`` at 20 peers, so a 10–19-peer median is reported here but not persisted.
        """
        return self.n_computed >= MIN_MEDIAN_PEERS

    def percentile_percent(self) -> int | None:
        """The 0..100 integer the API shows (spec §7.5)."""
        if self.percentile is None:
            return None
        return int(round(self.percentile * 100))


def evaluate(
    subject_value: float, peer_observations: list[Observation], *, horizon: str
) -> CohortResult:
    """Rank one subject against its peers (spec §7.5).

    ``percentile = (less + 0.5 * equal) / n`` over the COMPUTED peer values. Exact equality is
    used for ties, so the result is deterministic and independent of peer order; the 0.5 weight
    is what keeps a tie from depending on which token is listed first.
    """
    values = sorted(computed_values(peer_observations))
    required = peers_required(horizon)
    excluded = excluded_by_status(peer_observations)

    if len(values) < required:
        return CohortResult(
            status=ACCUMULATING if horizon == "7d" else INSUFFICIENT_SAMPLE,
            n_peers=len(peer_observations),
            n_computed=len(values),
            peers_required=required,
            excluded_by_status=excluded,
        )

    less = sum(1 for value in values if value < subject_value)
    equal = sum(1 for value in values if value == subject_value)
    return CohortResult(
        status=COMPUTED,
        n_peers=len(peer_observations),
        n_computed=len(values),
        peers_required=required,
        percentile=(less + 0.5 * equal) / len(values),
        rank_less=less,
        rank_equal=equal,
        benchmark=Benchmark.from_values(values),
        excluded_by_status=excluded,
    )


def cell_status(computed_count: int, *, horizon: str) -> str:
    """The publishability of a cell's distribution (data model §4.8 status enum)."""
    if computed_count >= peers_required(horizon):
        return COMPUTED
    return ACCUMULATING if horizon == "7d" else INSUFFICIENT_SAMPLE


def choose_rung(
    rungs: tuple[Criteria, ...],
    observations: list[Observation],
    *,
    subject_mint: str,
) -> tuple[Criteria, list[Observation]]:
    """Walk the ladder and stop at the first rung with enough COMPUTED peers.

    Returns the chosen rung and its peer observations (subject excluded). When no rung reaches
    the minimum, the widest rung is returned so the caller can publish its count and status
    instead of a percentile.
    """
    required = peers_required(rungs[0].horizon)
    chosen = rungs[-1]
    chosen_peers = peers(chosen, observations, subject_mint=subject_mint)
    for rung in rungs:
        candidates = peers(rung, observations, subject_mint=subject_mint)
        chosen, chosen_peers = rung, candidates
        if len(computed_values(candidates)) >= required:
            return chosen, candidates
    return chosen, chosen_peers
