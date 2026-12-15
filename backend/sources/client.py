"""CoinGecko Onchain client: transport, throttle, retries, ledger and HTTP cache.

Responsibilities are deliberately narrow — the client knows how to fetch an allowlisted
endpoint reliably and how to account for the call. It knows nothing about tokens, pools or
metrics, so the ingestion jobs in M2/M3/M5 can be built on top without changing it.

Behaviour (architecture §5):

* **8 workers, 2.5 rps, burst 1** — a shared token bucket plus a bounded worker semaphore.
  Burst 1 means no front-loading: concurrent workers are spaced by the sustained rate, never
  allowed a batch. Every retry attempt is throttled by the same limiter, and a 429 cooldown
  is stored on that same limiter, so a retry wave cannot exceed the design rate.
* **Retries** — 429 honours ``Retry-After`` (else 2/4/8s), 5xx and timeouts use 2/5/15s,
  three attempts total, with jitter. 4xx is never retried. A 429 also sets a shared cooldown
  so the other workers stop hammering the source (no retry storm).
* **Ledger** — one ``api_request`` row per attempt, cache hits included (``cache_hit=1``,
  ``credits_assumed=0``). The budget is a ``count(*)`` over that table, so it fails closed.
* **Cache** — ``http_cache`` with the TTL rules of architecture §5.3. Closed-bucket OHLCV is
  immutable and is never re-fetched or overwritten.
* **Single flight** — concurrent identical requests collapse into one network call.
* **Secrets** — the key lives in a header and is redacted from every message, exception and
  stored string. It is never part of a URL, a cache key or a cache value.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterator, Mapping

import httpx

from backend.config import (
    COINGECKO_BASE_URL,
    DEFAULT_BURST,
    DEFAULT_DAY_CAP,
    DEFAULT_HOUR_CAP,
    DEFAULT_RATE_PER_SECOND,
    DEFAULT_SCHEDULER_DAY_CAP,
    DEFAULT_SCHEDULER_HOUR_CAP,
    DEFAULT_WORKERS,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_READ_TIMEOUT,
    USER_AGENT,
)
from backend.sources.endpoints import ENDPOINTS, build_path
from backend.sources.errors import (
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
    redact,
)

#: Backoff schedules in seconds, indexed by the attempt that just failed.
BACKOFF_429 = (2.0, 4.0, 8.0)
BACKOFF_5XX = (2.0, 5.0, 15.0)

#: Sentinel expiry for immutable rows (year 9999); the ``immutable`` flag is authoritative.
NEVER_EXPIRES = 253402300799

#: Cache TTLs from architecture §5.3.
TTL_FEED = 120
TTL_TOKEN_POOLS = 6 * 3600
TTL_OPEN_OHLCV = 60

#: OHLCV bucket width, used to decide whether every bucket in a response is closed.
_BUCKET_SECONDS = {"hour": 3600, "day": 86400}

#: Token-bucket arithmetic tolerance. Floating-point refill can leave the bucket at
#: 0.9999999999999999 tokens; without this the wait is ~1e-17 s and the acquire loop spins
#: without making progress. The epsilon is far below one request per month.
_TOKEN_EPSILON = 1e-9

#: Smallest sleep the limiter will take, so every wait moves the clock forward.
_MIN_WAIT = 1e-3


@dataclass(frozen=True)
class ClientConfig:
    """Everything the client needs, resolved from the environment by :meth:`from_env`."""

    api_key: str = field(repr=False)
    base_url: str = COINGECKO_BASE_URL
    workers: int = DEFAULT_WORKERS
    rate_per_second: float = DEFAULT_RATE_PER_SECOND
    burst: float = DEFAULT_BURST
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    read_timeout: float = DEFAULT_READ_TIMEOUT
    hour_cap: int = DEFAULT_HOUR_CAP
    day_cap: int = DEFAULT_DAY_CAP
    #: Soft ceilings for *scheduled* (scheduler) traffic only. ``None`` means "no soft limit" —
    #: the caller uses the full hard caps (on-demand lookups). A value at or above the hard cap
    #: is clamped to the hard cap in ``__post_init__``: the reservation can shrink, never invert.
    scheduler_hour_cap: int | None = None
    scheduler_day_cap: int | None = None
    #: Which budget class this client spends from. Set once at construction; the scheduler sets
    #: ``"scheduler"``, on-demand leaves the default ``"ondemand"``.
    budget_class: str = "ondemand"
    max_attempts: int = 3
    jitter_ratio: float = 0.25
    user_agent: str = USER_AGENT
    cache_enabled: bool = True

    def __post_init__(self) -> None:
        if not self.api_key:
            raise MissingApiKey("COINGECKO_API_KEY is empty")
        if self.workers < 1:
            raise SourceError("workers must be >= 1")
        if self.rate_per_second <= 0:
            raise SourceError("rate_per_second must be > 0")
        if self.max_attempts < 1:
            raise SourceError("max_attempts must be >= 1")
        if self.scheduler_hour_cap is not None:
            object.__setattr__(self, "scheduler_hour_cap", min(max(0, self.scheduler_hour_cap), self.hour_cap))
        if self.scheduler_day_cap is not None:
            object.__setattr__(self, "scheduler_day_cap", min(max(0, self.scheduler_day_cap), self.day_cap))
        if self.budget_class not in ("scheduler", "ondemand"):
            raise SourceError(f"budget_class must be 'scheduler' or 'ondemand', not {self.budget_class!r}")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, scheduled: bool = False) -> "ClientConfig":
        """Build a config from ``COINGECKO_API_KEY``, ``CG_BASE_URL`` and the budget caps.

        ``scheduled=True`` builds a scheduler client: it spends from the soft caps
        (``BUDGET_SCHEDULER_HOUR_CAP`` / ``BUDGET_SCHEDULER_DAY_CAP``, defaults 1,140 and
        11,400) and is refused once the *global* ledger count reaches them, leaving the
        remainder of the hard budget (1,200/hour, 12,000/day) for on-demand lookups.
        ``scheduled=False`` (default) is the on-demand class and may use the full hard caps.
        """
        env = os.environ if env is None else env
        key = (env.get("COINGECKO_API_KEY") or "").strip()
        if not key:
            raise MissingApiKey("COINGECKO_API_KEY is not set")

        def as_int(name: str, default: int) -> int:
            raw = (env.get(name) or "").strip()
            if not raw:
                return default
            try:
                return int(raw)
            except ValueError:
                raise SourceError(f"{name} must be an integer") from None

        def as_float(name: str, default: float) -> float:
            raw = (env.get(name) or "").strip()
            if not raw:
                return default
            try:
                return float(raw)
            except ValueError:
                raise SourceError(f"{name} must be a number") from None

        return cls(
            api_key=key,
            base_url=(env.get("CG_BASE_URL") or COINGECKO_BASE_URL).strip(),
            workers=as_int("CG_WORKERS", DEFAULT_WORKERS),
            rate_per_second=as_float("CG_RATE_LIMIT", DEFAULT_RATE_PER_SECOND),
            hour_cap=as_int("BUDGET_HOUR_CAP", DEFAULT_HOUR_CAP),
            day_cap=as_int("BUDGET_DAY_CAP", DEFAULT_DAY_CAP),
            scheduler_hour_cap=(
                as_int("BUDGET_SCHEDULER_HOUR_CAP", DEFAULT_SCHEDULER_HOUR_CAP) if scheduled else None
            ),
            scheduler_day_cap=(
                as_int("BUDGET_SCHEDULER_DAY_CAP", DEFAULT_SCHEDULER_DAY_CAP) if scheduled else None
            ),
            budget_class="scheduler" if scheduled else "ondemand",
        )


@dataclass(frozen=True)
class FetchedResponse:
    """One successful fetch: the parsed body plus how it was obtained."""

    endpoint: str
    path: str
    status: int
    body: dict
    cache_hit: bool
    attempts: int
    fetched_at: int
    latency_ms: int
    cache_key: str = ""


class RateLimiter:
    """Token bucket with a shared cooldown, so a 429 pauses every worker."""

    def __init__(
        self,
        rate_per_second: float,
        burst: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rate = float(rate_per_second)
        self.burst = float(burst)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._tokens = float(burst)
        self._updated = clock()
        self._not_before = 0.0

    def acquire(self) -> None:
        """Block until one token is available."""
        while True:
            with self._lock:
                now = self._clock()
                if now < self._not_before:
                    wait = self._not_before - now
                else:
                    self._tokens = min(
                        self.burst, self._tokens + (now - self._updated) * self.rate
                    )
                    self._updated = now
                    if self._tokens >= 1.0 - _TOKEN_EPSILON:
                        self._tokens = max(0.0, self._tokens - 1.0)
                        return
                    wait = max((1.0 - self._tokens) / self.rate, _MIN_WAIT)
            self._sleep(wait)

    def pause(self, seconds: float) -> None:
        """Hold every worker back for ``seconds`` (used after a 429)."""
        if seconds <= 0:
            return
        with self._lock:
            self._not_before = max(self._not_before, self._clock() + seconds)


class _KeyLocks:
    """Per-key mutex that forgets keys once nobody holds them (single flight)."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._entries: dict[str, list] = {}

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        with self._guard:
            entry = self._entries.get(key)
            if entry is None:
                entry = [threading.Lock(), 0]
                self._entries[key] = entry
            entry[1] += 1
        lock: threading.Lock = entry[0]
        lock.acquire()
        try:
            yield
        finally:
            lock.release()
            with self._guard:
                entry[1] -= 1
                if entry[1] == 0:
                    self._entries.pop(key, None)


def cache_key(endpoint: str, path: str, params: Mapping[str, str]) -> str:
    """``sha256(endpoint | path | sorted query)`` — architecture §5.3."""
    query = "&".join(f"{k}={params[k]}" for k in sorted(params))
    return hashlib.sha256(f"{endpoint}|{path}|{query}".encode("utf-8")).hexdigest()


class CoinGeckoClient:
    """Synchronous, thread-safe client for the allowlisted Onchain endpoints."""

    def __init__(
        self,
        config: ClientConfig,
        connection: sqlite3.Connection,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        run_id: str | None = None,
    ) -> None:
        self.config = config
        self._conn = connection
        self._db_lock = threading.Lock()
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._run_id = run_id
        self._limiter = RateLimiter(
            config.rate_per_second, config.burst, clock=monotonic, sleep=sleep
        )
        self._workers = threading.BoundedSemaphore(config.workers)
        self._locks = _KeyLocks()
        self._http = httpx.Client(
            base_url=config.base_url.rstrip("/") + "/",
            headers={
                # The key never appears in a URL, a cache key or a stored body.
                "x-cg-pro-api-key": config.api_key,
                "Accept": "application/json",
                "User-Agent": config.user_agent,
            },
            timeout=httpx.Timeout(
                config.read_timeout,
                connect=config.connect_timeout,
                write=config.connect_timeout,
                pool=config.connect_timeout,
            ),
            limits=httpx.Limits(
                max_connections=config.workers, max_keepalive_connections=config.workers
            ),
            transport=transport,
            follow_redirects=False,
        )

    # -- lifecycle ---------------------------------------------------------
    @property
    def run_id(self) -> str | None:
        """The ``ingest_run`` id future ledger rows are attributed to."""
        return self._run_id

    def set_run_id(self, run_id: str | None) -> None:
        """Adopt a run id chosen after construction.

        A job claims its run id against the database (a finished id is never reused), which can
        only happen once the job has a connection — but every ledger row must carry it, so the
        client accepts the final value before the first request.
        """
        self._run_id = run_id

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "CoinGeckoClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- public API --------------------------------------------------------
    def get(
        self,
        endpoint: str,
        *,
        variables: Mapping[str, str] | None = None,
        params: Mapping[str, str] | None = None,
    ) -> FetchedResponse:
        """Fetch one allowlisted endpoint, through the cache when a rule applies."""
        if endpoint not in ENDPOINTS:
            raise UnknownEndpoint(f"endpoint {endpoint!r} is not in the allowlist")
        path = build_path(endpoint, variables)
        query = {k: str(v) for k, v in (params or {}).items() if v is not None}
        key = cache_key(endpoint, path, query)

        with self._locks.hold(key):
            if self.config.cache_enabled:
                hit = self._cache_lookup(key, endpoint, path)
                if hit is not None:
                    return hit
            return self._fetch(endpoint, path, query, key)

    # -- cache -------------------------------------------------------------
    def invalidate(self, key: str) -> None:
        """Drop a cached response that failed schema validation (never an immutable row)."""
        if not key:
            return
        with self._db_lock:
            self._conn.execute(
                "DELETE FROM http_cache WHERE cache_key = ? AND immutable = 0", (key,)
            )

    def _cache_lookup(self, key: str, endpoint: str, path: str) -> FetchedResponse | None:
        with self._db_lock:
            row = self._conn.execute(
                "SELECT http_status, body, immutable, expires_at, fetched_at"
                " FROM http_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        now = int(self._clock())
        if not row["immutable"] and int(row["expires_at"]) <= now:
            return None
        try:
            body = json.loads(row["body"])
        except (TypeError, ValueError):
            return None
        self._record(
            endpoint=endpoint,
            path=path,
            status=int(row["http_status"]),
            latency_ms=0,
            attempt=1,
            cache_hit=True,
            credits=0,
            error=None,
        )
        return FetchedResponse(
            endpoint=endpoint,
            path=path,
            status=int(row["http_status"]),
            body=body,
            cache_hit=True,
            attempts=0,
            fetched_at=int(row["fetched_at"]),
            latency_ms=0,
            cache_key=key,
        )

    def _cache_rule(self, endpoint: str, path: str, body: dict) -> tuple[bool, int] | None:
        """Return ``(immutable, expires_at)``, or ``None`` when the response must not be cached."""
        now = int(self._clock())
        if endpoint in ("new_pools", "pools", "trending_pools", "megafilter"):
            return (False, now + TTL_FEED)
        if endpoint == "token_pools":
            return (False, now + TTL_TOKEN_POOLS)
        if endpoint in ("token_ohlcv", "pool_ohlcv"):
            # An error body is never cached, and neither is an empty series: an empty
            # response may be a transient, so it must not become a permanent blackout.
            if body.get("errors"):
                return None
            attributes = body.get("data")
            rows = (
                attributes.get("attributes", {}).get("ohlcv_list")
                if isinstance(attributes, dict)
                else None
            )
            if not rows or not isinstance(rows, list):
                return None
            step = _BUCKET_SECONDS.get(path.rsplit("/", 1)[-1], _BUCKET_SECONDS["hour"])
            try:
                newest = max(int(row[0]) for row in rows if isinstance(row, list) and row)
            except (TypeError, ValueError, IndexError):
                return None
            if newest + step <= now:
                return (True, NEVER_EXPIRES)
            return (False, now + TTL_OPEN_OHLCV)
        # pool_detail has no TTL rule in architecture §5.3, so it is not cached.
        return None

    def _cache_store(self, key: str, endpoint: str, path: str, params: Mapping[str, str],
                     status: int, body: dict) -> None:
        rule = self._cache_rule(endpoint, path, body)
        if rule is None:
            return
        immutable, expires_at = rule
        payload = json.dumps(body, separators=(",", ":"), sort_keys=True)
        with self._db_lock:
            self._conn.execute(
                "INSERT INTO http_cache (cache_key, endpoint, path, params, http_status, body,"
                " body_bytes, immutable, fetched_at, expires_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(cache_key) DO UPDATE SET"
                "   http_status = excluded.http_status,"
                "   body = excluded.body,"
                "   body_bytes = excluded.body_bytes,"
                "   fetched_at = excluded.fetched_at,"
                "   expires_at = excluded.expires_at"
                " WHERE http_cache.immutable = 0",
                (
                    key,
                    endpoint,
                    path,
                    json.dumps(dict(params), sort_keys=True),
                    status,
                    payload,
                    len(payload.encode("utf-8")),
                    1 if immutable else 0,
                    int(self._clock()),
                    int(expires_at),
                ),
            )

    # -- request path ------------------------------------------------------
    def _fetch(self, endpoint: str, path: str, params: dict[str, str], key: str) -> FetchedResponse:
        attempt = 0
        while True:
            attempt += 1
            self._assert_budget()
            self._limiter.acquire()

            started = self._monotonic()
            status: int | None = None
            error: str | None = None
            response: httpx.Response | None = None

            self._workers.acquire()
            try:
                response = self._http.get(path, params=params)
                status = response.status_code
            except httpx.TimeoutException as exc:
                error = f"timeout: {type(exc).__name__}"
            except httpx.HTTPError as exc:
                error = f"transport: {type(exc).__name__}"
            finally:
                self._workers.release()

            latency_ms = int((self._monotonic() - started) * 1000)

            if error is not None:
                self._record(endpoint=endpoint, path=path, status=None, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1, error=error)
                if attempt < self.config.max_attempts:
                    self._sleep(self._jitter(self._backoff(BACKOFF_5XX, attempt)))
                    continue
                raise TransportFailure(f"{error} after {attempt} attempt(s) on {endpoint}")

            assert status is not None

            if status == 429:
                self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1, error="rate limited")
                if attempt < self.config.max_attempts:
                    wait = self._retry_after(response)
                    if wait is None:
                        wait = self._backoff(BACKOFF_429, attempt)
                    self._limiter.pause(wait)
                    self._sleep(self._jitter(wait))
                    continue
                raise RateLimited(f"HTTP 429 after {attempt} attempt(s) on {endpoint}")

            if status >= 500:
                self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1,
                             error=f"server error {status}")
                if attempt < self.config.max_attempts:
                    self._sleep(self._jitter(self._backoff(BACKOFF_5XX, attempt)))
                    continue
                raise ServerError(f"HTTP {status} after {attempt} attempt(s) on {endpoint}")

            if status in (401, 403):
                self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1,
                             error=f"auth {status}")
                raise AuthError(
                    f"HTTP {status} on {endpoint}: the API key is rejected or not entitled"
                )

            if status >= 400:
                detail = self._redact(self._snippet(response))
                self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1,
                             error=f"HTTP {status} {detail}".strip())
                raise RequestRejected(status, detail)

            body, parse_error = self._parse(response)
            if parse_error is not None:
                self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                             attempt=attempt, cache_hit=False, credits=1, error=parse_error)
                raise MalformedResponse(f"{parse_error} on {endpoint}")

            assert body is not None
            self._record(endpoint=endpoint, path=path, status=status, latency_ms=latency_ms,
                         attempt=attempt, cache_hit=False, credits=1, error=None)
            if self.config.cache_enabled:
                self._cache_store(key, endpoint, path, params, status, body)
            return FetchedResponse(
                endpoint=endpoint,
                path=path,
                status=status,
                body=body,
                cache_hit=False,
                attempts=attempt,
                fetched_at=int(self._clock()),
                latency_ms=latency_ms,
                cache_key=key,
            )

    # -- response handling -------------------------------------------------
    def _parse(self, response: httpx.Response) -> tuple[dict | None, str | None]:
        try:
            payload = response.json()
        except ValueError:
            return None, "malformed JSON"
        if not isinstance(payload, dict):
            return None, "response is not a JSON object"
        return payload, None

    def _retry_after(self, response: httpx.Response) -> float | None:
        raw = response.headers.get("Retry-After")
        if not raw:
            return None
        raw = raw.strip()
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
        try:  # HTTP-date form
            when = datetime.strptime(raw, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
        return max(0.0, when.timestamp() - self._clock())

    def _snippet(self, response: httpx.Response) -> str:
        try:
            return (response.text or "")[:200]
        except Exception:  # pragma: no cover - defensive
            return ""

    def _redact(self, text: str) -> str:
        return redact(text, self.config.api_key)

    # -- budget and ledger -------------------------------------------------
    def _calls_since(self, since: int) -> int:
        with self._db_lock:
            row = self._conn.execute(
                "SELECT count(*) FROM api_request WHERE cache_hit = 0 AND requested_at >= ?",
                (since,),
            ).fetchone()
        return int(row[0])

    def _effective_cap(self, window: str) -> int:
        """The cap this client's class must respect for ``window`` ('hour' or 'day').

        Scheduler clients stop at their soft cap; on-demand clients use the hard cap. The soft
        cap is already clamped to the hard cap, so the effective cap never exceeds the hard cap.
        """
        if self.config.budget_class == "scheduler":
            soft = self.config.scheduler_hour_cap if window == "hour" else self.config.scheduler_day_cap
            if soft is not None:
                return soft
        return self.config.hour_cap if window == "hour" else self.config.day_cap

    def _assert_budget(self) -> None:
        now = int(self._clock())
        hour = self._calls_since(now - 3600)
        hour_cap = self._effective_cap("hour")
        if hour >= hour_cap:
            raise BudgetExhausted("hour", hour, hour_cap)
        day = self._calls_since(now - 86400)
        day_cap = self._effective_cap("day")
        if day >= day_cap:
            raise BudgetExhausted("day", day, day_cap)

    def _record(
        self,
        *,
        endpoint: str,
        path: str,
        status: int | None,
        latency_ms: int,
        attempt: int,
        cache_hit: bool,
        credits: int,
        error: str | None,
    ) -> None:
        """Write one ledger row. ``credits_assumed`` is an assumption, never billing data."""
        now = int(self._clock())
        with self._db_lock:
            self._conn.execute(
                "INSERT INTO api_request (run_id, endpoint, path, http_status, latency_ms,"
                " attempt, cache_hit, credits_assumed, requested_at, error)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    self._run_id,
                    endpoint,
                    path,
                    status,
                    latency_ms,
                    attempt,
                    1 if cache_hit else 0,
                    credits,
                    now,
                    self._redact(error) if error else None,
                ),
            )

    # -- small helpers -----------------------------------------------------
    def _backoff(self, schedule: tuple[float, ...], attempt: int) -> float:
        return schedule[min(attempt - 1, len(schedule) - 1)]

    def _jitter(self, base: float) -> float:
        return base * (1.0 + self._rng.uniform(0.0, self.config.jitter_ratio))

