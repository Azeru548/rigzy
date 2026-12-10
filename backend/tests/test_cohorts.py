"""M6 engine tests: buckets, ladder, tie handling and the minimum-sample gates.

Every expectation here comes from Phase 2 §6 and §7.5, and the percentile vectors are computed by
hand in the test so a change in the implementation has to disagree with arithmetic, not with
itself.
"""

from __future__ import annotations

import pytest

from backend.engine.cohorts import (
    ACCUMULATING,
    ANY,
    COMPUTED,
    INSUFFICIENT_SAMPLE,
    MIN_MEDIAN_PEERS,
    MIN_PERCENTILE_PEERS,
    Observation,
    age_bucket,
    cell_members,
    cell_status,
    choose_rung,
    evaluate,
    excluded_by_status,
    ladder,
    matches,
    month_end,
    peers,
    peers_required,
    quantile,
    week_start,
)


def obs(
    mint: str,
    *,
    day: str = "2026-12-04",
    dex: str = "pumpswap",
    quote: str = "SOL",
    status: str = COMPUTED,
    value: float | None = 0.1,
) -> Observation:
    return Observation(
        mint=mint, launch_day=day, dex=dex, quote_class=quote, status=status, value=value
    )


def computed_peer(index: int, value: float, **kwargs) -> Observation:
    return obs(f"peer{index:03d}", value=value, **kwargs)


# --------------------------------------------------------------------------- #
# age buckets
# --------------------------------------------------------------------------- #
def test_age_bucket_boundaries() -> None:
    hour = 3600
    day = 86400
    cases = [
        (0, "<1h"),
        (hour - 1, "<1h"),
        (hour, "1-6h"),
        (6 * hour - 1, "1-6h"),
        (6 * hour, "6-24h"),
        (day - 1, "6-24h"),
        (day, "1-3d"),
        (3 * day - 1, "1-3d"),
        (3 * day, "3-7d"),
        (7 * day - 1, "3-7d"),
        (7 * day, "7-30d"),
        (30 * day - 1, "7-30d"),
        (30 * day, ">30d"),
    ]
    for seconds, expected in cases:
        assert age_bucket(seconds) == expected, seconds


def test_age_bucket_rejects_negative_age() -> None:
    with pytest.raises(ValueError):
        age_bucket(-1)


def test_peers_required_uses_the_spec_thresholds() -> None:
    assert MIN_PERCENTILE_PEERS == 20
    assert peers_required("1h") == 20
    assert peers_required("24h") == 20
    assert peers_required("7d") == 20


# --------------------------------------------------------------------------- #
# ladder and matching
# --------------------------------------------------------------------------- #
def test_week_and_month_anchors() -> None:
    # 2026-12-04 is a Friday; its UTC week starts Monday 2026-11-30.
    assert week_start("2026-12-04") == "2026-11-30"
    assert month_end("2026-12-04") == "2026-12-31"
    assert month_end("2026-02-10") == "2026-02-28"


def test_ladder_order_and_dimensions() -> None:
    rungs = ladder("24h", "2026-12-04", "pumpswap", "SOL")
    assert [rung.level for rung in rungs] == [
        "EXACT", "DROP_DEX", "DROP_QUOTE", "WEEK", "MONTH"
    ]
    assert (rungs[0].dex, rungs[0].quote_class) == ("pumpswap", "SOL")
    assert (rungs[1].dex, rungs[1].quote_class) == (ANY, "SOL")
    assert (rungs[2].dex, rungs[2].quote_class) == (ANY, ANY)
    assert (rungs[3].window_start, rungs[3].window_end) == ("2026-11-30", "2026-12-06")
    assert (rungs[4].window_start, rungs[4].window_end) == ("2026-12-01", "2026-12-31")

    assert rungs[0].cell_key == "24h|2026-12-04|pumpswap|SOL"
    assert rungs[2].cell_key == "24h|2026-12-04|*|*"
    assert rungs[0].widened_fields == ()
    assert rungs[3].widened_fields == ("dex", "quote_class", "window")


def test_matching_separates_dex_and_quote_class() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    same = obs("a")
    other_dex = obs("b", dex="raydium-launchlab")
    other_quote = obs("c", quote="USDC")

    assert matches(rungs[0], same)
    assert not matches(rungs[0], other_dex)
    assert not matches(rungs[0], other_quote)

    assert matches(rungs[1], other_dex)
    assert not matches(rungs[1], other_quote)
    assert matches(rungs[2], other_quote)


def test_matching_keeps_launch_periods_apart_until_the_window_widens() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    same_day = obs("a")
    next_day = obs("b", day="2026-12-05")
    far = obs("c", day="2026-12-20")

    assert matches(rungs[0], same_day)
    assert not matches(rungs[0], next_day)
    assert not matches(rungs[2], next_day)
    assert matches(rungs[3], next_day)  # inside the 7-day window
    assert not matches(rungs[3], far)
    assert matches(rungs[4], far)  # inside the calendar month


def test_subject_is_excluded_from_its_own_cohort() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    observations = [obs("subject", value=9.0), computed_peer(1, 0.1), computed_peer(2, 0.2)]

    assert [o.mint for o in peers(rungs[0], observations, subject_mint="subject")] == [
        "peer001", "peer002"
    ]
    assert len(cell_members(rungs[0], observations)) == 3


# --------------------------------------------------------------------------- #
# quantiles and percentiles
# --------------------------------------------------------------------------- #
def test_quantile_matches_hand_computation() -> None:
    assert quantile([1.0, 2.0, 3.0, 4.0], 0.5) == pytest.approx(2.5)
    assert quantile([1.0, 2.0, 3.0, 4.0], 0.25) == pytest.approx(1.75)
    assert quantile([1.0, 2.0, 3.0, 4.0], 0.75) == pytest.approx(3.25)
    assert quantile([1.0, 2.0, 3.0, 4.0], 0.9) == pytest.approx(3.7)
    assert quantile([1.0, 2.0, 3.0, 4.0, 5.0], 0.5) == pytest.approx(3.0)
    assert quantile([7.0], 0.9) == 7.0


def test_quantile_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        quantile([], 0.5)
    with pytest.raises(ValueError):
        quantile([1.0], 1.5)


def test_percentile_is_hand_computed_with_ties() -> None:
    """(less + 0.5 * equal) / n over the COMPUTED peers, ties weighted at one half."""
    peers_1_to_20 = [computed_peer(index, float(index)) for index in range(1, 21)]

    top = evaluate(20.0, peers_1_to_20, horizon="1h")
    assert top.status == COMPUTED
    assert (top.rank_less, top.rank_equal) == (19, 1)
    assert top.percentile == pytest.approx(19.5 / 20)

    above = evaluate(25.0, peers_1_to_20, horizon="1h")
    assert (above.rank_less, above.rank_equal) == (20, 0)
    assert above.percentile == pytest.approx(1.0)

    below = evaluate(0.5, peers_1_to_20, horizon="1h")
    assert (below.rank_less, below.rank_equal) == (0, 0)
    assert below.percentile == pytest.approx(0.0)


def test_percentile_does_not_depend_on_peer_order() -> None:
    forward = [computed_peer(index, float(index)) for index in range(1, 21)]
    backward = list(reversed(forward))
    assert (
        evaluate(7.5, forward, horizon="1h").percentile
        == evaluate(7.5, backward, horizon="1h").percentile
    )


def test_benchmark_quartiles_come_from_the_peer_values() -> None:
    result = evaluate(0.5, [computed_peer(i, float(i)) for i in range(1, 21)], horizon="1h")
    assert result.benchmark is not None
    assert result.benchmark.min_value == 1.0
    assert result.benchmark.max_value == 20.0
    assert result.benchmark.p50 == pytest.approx(10.5)
    assert result.benchmark.p25 == pytest.approx(5.75)
    assert result.benchmark.p90 == pytest.approx(18.1)


# --------------------------------------------------------------------------- #
# minimum sample sizes and non-computed peers
# --------------------------------------------------------------------------- #
def test_nineteen_peers_is_insufficient_and_has_no_numbers() -> None:
    result = evaluate(5.0, [computed_peer(i, float(i)) for i in range(1, 20)], horizon="24h")
    assert result.status == INSUFFICIENT_SAMPLE
    assert result.n_computed == 19
    assert result.percentile is None
    assert result.benchmark is None
    assert result.rank_less is None
    assert result.median_available  # 19 >= 10, reported but not persisted


def test_seven_day_below_threshold_is_accumulating() -> None:
    result = evaluate(5.0, [computed_peer(i, float(i)) for i in range(1, 4)], horizon="7d")
    assert result.status == ACCUMULATING
    assert result.percentile is None
    assert result.peers_required == 20


def test_non_computed_peers_are_counted_and_never_imputed() -> None:
    peers_list = [computed_peer(i, float(i)) for i in range(1, 21)]
    peers_list += [
        obs("gap", status="GAP", value=None),
        obs("failed", status="UNAVAILABLE", value=None),
        obs("young", status="NOT_YET_ELAPSED", value=None),
    ]
    result = evaluate(5.0, peers_list, horizon="1h")

    assert result.n_peers == 23
    assert result.n_computed == 20
    assert result.excluded_by_status == {
        "GAP": 1, "NOT_YET_ELAPSED": 1, "UNAVAILABLE": 1
    }
    assert result.benchmark is not None
    assert result.benchmark.max_value == 20.0


def test_excluded_by_status_ignores_computed_rows() -> None:
    assert excluded_by_status(
        [computed_peer(1, 1.0), obs("g", status="GAP", value=None)]
    ) == {"GAP": 1}


def test_cell_status_follows_the_threshold() -> None:
    assert cell_status(20, horizon="1h") == COMPUTED
    assert cell_status(19, horizon="1h") == INSUFFICIENT_SAMPLE
    assert cell_status(19, horizon="7d") == ACCUMULATING
    assert MIN_MEDIAN_PEERS == 10


# --------------------------------------------------------------------------- #
# ladder selection
# --------------------------------------------------------------------------- #
def test_rung_stops_at_the_first_sufficient_level() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    observations = [computed_peer(i, float(i)) for i in range(1, 21)]

    chosen, chosen_peers = choose_rung(rungs, observations, subject_mint="subject")
    assert chosen.level == "EXACT"
    assert len(chosen_peers) == 20


def test_rung_widens_when_the_day_is_thin() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    observations = [
        computed_peer(i, float(i), day="2026-12-05") for i in range(1, 21)
    ]

    chosen, chosen_peers = choose_rung(rungs, observations, subject_mint="subject")
    assert chosen.level == "WEEK"
    assert chosen.window_start == "2026-11-30"
    assert len(chosen_peers) == 20


def test_rung_falls_back_to_the_widest_cell() -> None:
    rungs = ladder("1h", "2026-12-04", "pumpswap", "SOL")
    observations = [computed_peer(i, float(i)) for i in range(1, 4)]

    chosen, chosen_peers = choose_rung(rungs, observations, subject_mint="subject")
    assert chosen.level == "MONTH"
    assert len(chosen_peers) == 3
