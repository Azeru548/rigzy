"""Configuration for the Rigzy backend.

Resolution order is the environment only: nothing is read from a file here, so a missing
variable is a startup error rather than a silent default. Secrets are never logged.
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------- #
# database
# --------------------------------------------------------------------------- #
#: Environment variable that overrides the database location (``/data/rigzy.db`` on Fly).
DB_PATH_ENV = "DB_PATH"

#: Default location for local development. ``var/`` is git-ignored.
DEFAULT_DB_PATH = Path("var") / "rigzy.db"

#: Durability / correctness settings applied to every connection.
#:
#: * ``foreign_keys = ON``      — SQLite disables FK enforcement per connection by default;
#:                                the schema's ON DELETE CASCADE / REFERENCES are inert without it.
#: * ``journal_mode = WAL``     — one writer, concurrent readers (the API reads while jobs write).
#: * ``synchronous = NORMAL``   — durable across process crashes in WAL mode; the documented
#:                                setting for this workload (data model §3, §9).
#: * ``busy_timeout = 5000``    — a writer waits for a reader instead of failing with "database is locked".
PRAGMAS: tuple[tuple[str, str], ...] = (
    ("journal_mode", "WAL"),
    ("synchronous", "NORMAL"),
    ("foreign_keys", "ON"),
    ("busy_timeout", "5000"),
)


def db_path() -> Path:
    """Return the configured database path (``DB_PATH`` env var wins)."""
    raw = os.environ.get(DB_PATH_ENV)
    return Path(raw) if raw else DEFAULT_DB_PATH


# --------------------------------------------------------------------------- #
# source client (CoinGecko Onchain)
# --------------------------------------------------------------------------- #
#: Analyst entitlement endpoint. The key travels in ``x-cg-pro-api-key`` only.
COINGECKO_BASE_URL = "https://pro-api.coingecko.com/api/v3/onchain"

#: Measured throughput design point (spec §5.3): 12 workers reached 2.27 rps, 32 workers
#: reached 2.88 rps with ~9x latency, so the client stops at 8 workers / 2.5 rps.
DEFAULT_WORKERS = 8
DEFAULT_RATE_PER_SECOND = 2.5

#: Burst is one token: the bucket never front-loads a batch, so 8 workers cannot emit more
#: than the sustained rate (2.5 rps) even for an instant. A larger burst (the earlier 10)
#: let a cold pool of workers spend ten calls back-to-back before the rate applied, which is
#: exactly the shape a per-minute source limit punishes.
DEFAULT_BURST = 1.0

#: Observed p95 latency was 13 s at 32 workers; connect is short, read is generous.
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_READ_TIMEOUT = 20.0

#: Application-level caps: <= 2.4% of 500k/month at an assumed 1 credit per call.
#: These are the *global hard limits*. No caller may exceed them, whatever its class.
DEFAULT_HOUR_CAP = 1200
DEFAULT_DAY_CAP = 12000

#: Scheduler soft limits. Scheduled ingestion may use the global budget only up to these
#: ceilings; the gap (60/hour and 600/day) stays reserved for on-demand user lookups, so a
#: full scheduler can never starve a user search. On-demand callers use the hard limits.
#: Tunable via ``BUDGET_SCHEDULER_HOUR_CAP`` / ``BUDGET_SCHEDULER_DAY_CAP``; a value above
#: the hard limit is clamped down to it — the reservation can shrink but never invert.
DEFAULT_SCHEDULER_HOUR_CAP = 1140
DEFAULT_SCHEDULER_DAY_CAP = 11400

USER_AGENT = "rigzy/0.1 (+https://rigzy.xyz)"

# --------------------------------------------------------------------------- #
# forward observation retention (P2)
# --------------------------------------------------------------------------- #
#: Rolling flow rows describe a window that ends at the observation, so they lose meaning fast.
#: Fourteen days is the default; change it with ``FLOW_RETENTION_DAYS`` before enabling long runs.
DEFAULT_FLOW_RETENTION_DAYS = 14

#: Reserve rows are a sparse series with a longer useful life ("change since first observation").
#: Ninety days is the default; change it with ``RESERVE_RETENTION_DAYS``.
DEFAULT_RESERVE_RETENTION_DAYS = 90


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 1 else default


def flow_retention_days() -> int:
    """Days of rolling-flow rows to keep (``FLOW_RETENTION_DAYS``, default 30)."""
    return _positive_int_env("FLOW_RETENTION_DAYS", DEFAULT_FLOW_RETENTION_DAYS)


def reserve_retention_days() -> int:
    """Days of reserve rows to keep (``RESERVE_RETENTION_DAYS``, default 365)."""
    return _positive_int_env("RESERVE_RETENTION_DAYS", DEFAULT_RESERVE_RETENTION_DAYS)
