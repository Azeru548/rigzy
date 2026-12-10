"""M6 job tests: cohort membership, persistence, idempotency and failure isolation.

Each test uses a real migrated SQLite database and the real job; only the clock and the data are
synthetic. Values are chosen so every percentile and quartile can be checked by hand.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.db.invariants import check_invariants
from backend.jobs import cohort_snapshot as job
from backend.jobs.cohort_snapshot import CohortOptions, run_cohorts, select_work
from backend.tests.helpers import add_metric, add_pool, add_token

#: 2026-12-09T19:00:00Z — 33 hours after a 2026-12-08T10:00Z launch.
AS_OF = int(datetime(2026, 12, 9, 19, 0, 0, tzinfo=timezone.utc).timestamp())


#: Base58 alphabet without the characters Solana addresses never contain (0, O, I, l).
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _tag(index: int) -> str:
    """A base58-safe tag, so a fixture mint passes the same validation as a real one."""
    value = index + 1
    digits = ""
    while value:
        digits = _B58[value % 58] + digits
        value //= 58
    return digits.rjust(3, "1")


def _mint(index: int) -> str:
    base = "Peer" + _tag(index)
    return base + "p" * (40 - len(base))


def _pool(index: int) -> str:
    base = "Pool" + _tag(index)
    return base + "q" * (38 - len(base))


def _ts(day: str, hour: int = 10, minute: int = 0) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00+00:00").timestamp())


def launch(
    db: sqlite3.Connection,
    index: int,
    *,
    day: str = "2026-12-08",
    hour: int = 10,
    dex: str = "pump-fun",
    quote: str = "SOL",
    status: str = "COMPUTED",
    value: float | None = None,
    confidence: str | None = "HIGH",
    state: str = "OBSERVING",
    horizon: str = "1h",
    with_pool: bool = True,
) -> str:
    """One launched token with a canonical pool and one metric row."""
    mint = _mint(index)
    stamp = _ts(day, hour)
    add_token(db, mint, launch_ts=stamp, state=state, confidence=confidence, symbol=None)
    if with_pool:
        add_pool(db, _pool(index), mint=mint, created_ts=stamp, dex=dex, quote_class=quote)
        db.execute("UPDATE token SET canonical_pool = ? WHERE mint = ?", (_pool(index), mint))
    add_metric(
        db,
        mint,
        metric="price_change",
        horizon=horizon,
        status=status,
        value=value if value is not None else float(index),
    )
    return mint


def snapshots(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT * FROM cohort_snapshot ORDER BY mint, horizon").fetchall()
    return [dict(row) for row in rows]


def cells(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT * FROM cohort_cell ORDER BY cell_key").fetchall()
    return [dict(row) for row in rows]


# --------------------------------------------------------------------------- #
# matching and exclusion
# --------------------------------------------------------------------------- #
def test_subject_is_compared_with_its_own_cell_and_without_itself(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=21.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    result = run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)

    assert result.outcome == "ok"
    [row] = snapshots(db)
    assert row["mint"] == subject
    assert row["level"] == "EXACT"
    assert row["cell_key"] == "1h|2026-12-08|pump-fun|SOL"
    # 20 peers, not 21: the subject is never in its own peer set (spec §7.5).
    assert row["n_peers"] == 20
    assert row["n_computed"] == 20
    assert row["rank_less"] == 20
    assert row["rank_equal"] == 0
    assert row["percentile"] == pytest.approx(1.0)
    assert row["status"] == "COMPUTED"
    assert row["age_bucket"] == "1-3d"
    assert row["value"] == pytest.approx(21.0)

    # The cell keeps all 21 members; only the subject's own percentile drops one.
    [cell] = cells(db)
    assert cell["n_peers"] == 21
    assert cell["n_computed"] == 21
    assert cell["p50"] == pytest.approx(11.0)


def test_percentile_matches_the_hand_computed_value(db: sqlite3.Connection) -> None:
    # Subject 10.0 ties the peer valued 10.0: less=9, equal=1 -> (9 + 0.5) / 20 = 0.475.
    subject = launch(db, 0, value=10.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert (row["rank_less"], row["rank_equal"]) == (9, 1)
    assert row["percentile"] == pytest.approx(0.475)
    assert row["p50"] == pytest.approx(10.5)


def test_dex_dimension_is_dropped_before_the_quote_dimension(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 21):
        launch(db, index, dex="raydium-launchlab", value=float(index))

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["level"] == "DROP_DEX"
    assert row["cell_key"] == "1h|2026-12-08|*|SOL"
    assert row["n_computed"] == 20


def test_quote_class_separation_needs_the_second_drop(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 21):
        launch(db, index, quote="STABLE", value=float(index))

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["level"] == "DROP_QUOTE"
    assert row["cell_key"] == "1h|2026-12-08|*|*"


def test_other_launch_days_enter_only_through_the_widened_window(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, day="2026-12-04", value=1.0)
    for index in range(1, 21):
        launch(db, index, day="2026-12-05", value=float(index))
    # Outside the week and the month: never comparable.
    for index in range(21, 31):
        launch(db, index, day="2026-11-10", value=float(index))

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["level"] == "WEEK"
    assert (row["window_start"], row["window_end"]) == ("2026-11-30", "2026-12-06")
    assert row["n_computed"] == 20


def test_non_computed_peers_are_counted_but_never_ranked(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=5.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))
    for index in range(21, 24):
        launch(db, index, status="GAP", value=None)

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["n_peers"] == 23
    assert row["n_computed"] == 20
    assert json.loads(row["excluded_by_status"]) == {"GAP": 3}
    assert row["percentile"] == pytest.approx(0.225)  # less=4 (1..4), equal=1 (5.0)


def test_low_confidence_and_excluded_tokens_are_not_peers(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 20):
        launch(db, index, value=float(index))
    launch(db, 20, confidence="LOW", value=99.0)
    launch(db, 21, state="EXCLUDED", value=99.0)

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["n_computed"] == 19  # the two extra tokens are not comparable
    assert row["status"] == "INSUFFICIENT_SAMPLE"


def test_a_token_without_a_canonical_pool_is_not_a_peer(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))
    launch(db, 21, with_pool=False, value=99.0)

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["n_computed"] == 20
    assert row["level"] == "EXACT"


# --------------------------------------------------------------------------- #
# minimum sample sizes
# --------------------------------------------------------------------------- #
def test_small_cohort_publishes_no_numbers(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=3.0)
    for index in range(1, 7):
        launch(db, index, value=float(index))

    run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["status"] == "INSUFFICIENT_SAMPLE"
    assert row["percentile"] is None
    assert row["p50"] is None
    assert row["p25"] is None
    assert row["n_computed"] == 6
    assert row["peers_required"] == 20

    [cell] = cells(db)
    assert cell["status"] == "INSUFFICIENT_SAMPLE"
    assert cell["p50"] is None
    assert check_invariants(db) == []


def test_seven_day_stays_accumulating_below_twenty_peers(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, day="2026-12-01", value=2.0, horizon="7d")
    for index in range(1, 4):
        launch(db, index, day="2026-12-01", value=float(index), horizon="7d")

    run_cohorts(db, CohortOptions(mints=(subject,), horizons=("7d",)), now=AS_OF)
    [row] = snapshots(db)

    assert row["horizon"] == "7d"
    assert row["status"] == "ACCUMULATING"
    assert row["percentile"] is None
    assert row["peers_required"] == 20


def test_subject_without_a_computed_metric_is_not_ranked(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, status="GAP", value=None)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    result = run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)

    assert snapshots(db) == []
    assert result.counters["subject_statuses"]["1h"] == {"GAP": 1}
    assert result.counters["snapshots_written"] == 0


def test_metric_rows_missing_are_counted_separately(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    result = run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)
    [row] = snapshots(db)

    assert row["horizon"] == "1h"
    assert result.counters["subject_statuses"]["24h"] == {"MISSING": 1}
    assert result.counters["metric_rows_missing"] == 3  # 6h, 24h, 7d


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
def test_repeat_generation_is_idempotent(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=5.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    options = CohortOptions(mints=(subject,), horizons=("1h",))
    first = run_cohorts(db, options, now=AS_OF)
    before = snapshots(db)
    second = run_cohorts(db, options, now=AS_OF)
    after = snapshots(db)

    assert first.run_id == second.run_id
    assert before == after
    assert len(after) == 1  # one row per (mint, horizon, hour), not per run
    assert db.execute("SELECT count(*) FROM ingest_run").fetchone()[0] == 1
    assert second.counters["snapshots_written"] == 1


def test_snapshot_is_reproducible_from_the_same_data(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    """Same data and same clock in a different database produce the same rows."""
    other = _file_db(tmp_path / "other.db")
    try:
        for database in (db, other):
            launch(database, 0, value=5.0)
            for index in range(1, 21):
                launch(database, index, value=float(index))
            run_cohorts(database, CohortOptions(mints=(_mint(0),)), now=AS_OF)

        assert snapshots(db) == snapshots(other)
    finally:
        other.close()


def _file_db(path: Path) -> sqlite3.Connection:
    from backend.db.connect import connect
    from backend.db.migrations import migrate

    conn = connect(path)
    migrate(conn)
    return conn


def test_dry_run_writes_nothing(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=5.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    result = run_cohorts(db, CohortOptions(mints=(subject,), dry_run=True), now=AS_OF)

    assert snapshots(db) == []
    assert cells(db) == []
    assert result.counters["snapshots_written"] == 0
    assert result.counters["snapshots_computed"] == 1


def test_a_failed_write_rolls_back_the_whole_subject(
    db: sqlite3.Connection, monkeypatch
) -> None:
    subject = launch(db, 0, value=5.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))

    def explode(*args, **kwargs):
        raise sqlite3.IntegrityError("simulated write failure")

    monkeypatch.setattr(job, "_write_snapshot", explode)
    result = run_cohorts(db, CohortOptions(mints=(subject,)), now=AS_OF)

    assert result.outcome == "failed"
    assert result.counters["tokens_failed"] == 1
    assert result.counters["snapshots_written"] == 0
    assert snapshots(db) == []
    assert cells(db) == []  # the cell write in the same transaction rolled back too
    assert check_invariants(db) == []


def test_invariants_hold_after_a_full_run(db: sqlite3.Connection) -> None:
    for index in range(0, 25):
        launch(db, index, value=float(index))

    result = run_cohorts(db, CohortOptions(horizons=("1h",)), now=AS_OF)

    assert result.counters["tokens_processed"] == 25
    assert len(snapshots(db)) == 25
    assert check_invariants(db) == []


# --------------------------------------------------------------------------- #
# work list and CLI
# --------------------------------------------------------------------------- #
def test_work_list_respects_eligibility_and_the_batch_bound(db: sqlite3.Connection) -> None:
    for index in range(0, 5):
        launch(db, index, value=float(index))
    launch(db, 10, confidence="LOW", value=1.0)
    launch(db, 11, state="EXCLUDED", value=1.0)
    launch(db, 12, with_pool=False, value=1.0)

    mints = select_work(db, CohortOptions())
    assert len(mints) == 5
    assert len(select_work(db, CohortOptions(limit=2))) == 2


def test_cli_writes_a_report_and_exits_zero(tmp_path: Path) -> None:
    path = tmp_path / "cohort.db"
    database = _file_db(path)
    try:
        for index in range(0, 22):
            launch(database, index, value=float(index))
    finally:
        database.close()
    report = tmp_path / "report.json"

    code = job.main(["--db", str(path), "--report", str(report), "--quiet"])

    assert code == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["job"] == "cohort_snapshot"
    assert payload["counters"]["tokens_processed"] == 22
    assert payload["counters"]["snapshots_computed"] == 22
    assert payload["tokens"][0]["mint"] in {_mint(i) for i in range(22)}


def test_cli_names_an_ineligible_mint_exits_partial(tmp_path: Path) -> None:
    path = tmp_path / "cohort.db"
    database = _file_db(path)
    try:
        launch(database, 0, value=1.0)
    finally:
        database.close()
    missing = "H" * 40

    code = job.main(["--db", str(path), "--mint", missing, "--quiet"])

    assert code == 3


def test_cli_rejects_a_malformed_mint(db: sqlite3.Connection, tmp_path: Path) -> None:
    code = job.main(["--db", str(tmp_path / "cohort.db"), "--mint", "not-a-mint", "--quiet"])
    assert code == 1


# --------------------------------------------------------------------------- #
# metric identity and liquidity
# --------------------------------------------------------------------------- #
def test_only_price_change_is_cohorted(db: sqlite3.Connection) -> None:
    subject = launch(db, 0, value=1.0)
    for index in range(1, 21):
        launch(db, index, value=float(index))
        add_metric(db, _mint(index), metric="volume_decay", horizon="", status="COMPUTED", value=0.5)

    result = run_cohorts(db, CohortOptions(mints=(subject,), horizons=("1h",)), now=AS_OF)

    assert {row["horizon"] for row in snapshots(db)} == {"1h"}
    assert result.counters["snapshots_written"] == 1


def test_no_cohort_code_reads_the_current_reserve_snapshot() -> None:
    """AC14: liquidity is neither a key nor a value here (spec §6.1)."""
    for module in (job, __import__("backend.engine.cohorts", fromlist=["cohorts"])):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "reserve_usd_current" not in source
