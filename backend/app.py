"""M7/M8 — the read-only FastAPI application (architecture §1, §3, §3.6).

One process, one SQLite file, no writes. The app adds three things to the routes:

* a single error body for every failure (``{"error": {code, message}}``);
* CORS limited to an explicit allowlist, because the frontend is a different origin;
* ``Cache-Control`` on API reads, matching the frontend's ``revalidate`` window.

Health is split on purpose (M8):

* ``/health`` is **liveness**: the process answers and the database is readable. A Fly check must
  not fail because a job is late — a restart would not fix that and would stop ingestion.
* ``/health/ingestion`` is **freshness**: last success per stage, per-stage status, run failures in
  the last day, and an explicit reason per stale stage. It returns 503 when ingestion is not
  healthy, so a stale pipeline can never be read as "fine because the database opens".

Neither endpoint exposes a path, a credential or a request-ledger total.

Run it with::

    ./.venv/Scripts/python -m backend.app --db var/m2_discovery.db --port 8000
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.deps import open_db
from backend.api.errors import ApiError
from backend.api.routes_tokens import router as tokens_router
from backend.api.schemas import (
    VERSION,
    DbHealth,
    HealthResponse,
    IngestionHealth,
    JobHealth,
    RunInfo,
)
from backend.config import db_path as configured_db_path
from backend.db import repo
from backend.db.connect import connect

#: Local development origins; override with a comma-separated list in production.
DEFAULT_ORIGINS = ("http://localhost:3000", "http://127.0.0.1:3000")

#: Expected gap between successful runs of each stage (spec §5.2). A test asserts this matches
#: `backend.jobs.schedule.INTERVALS`, so the health contract cannot drift from the scheduler.
EXPECTED_INTERVALS: dict[str, int] = {
    "discover": 30 * 60,
    "resolve": 30 * 60,
    "observe": 60 * 60,
    "cohort_snapshot": 60 * 60,
}

CACHE_CONTROL = "public, s-maxage=60, stale-while-revalidate=300"

DAY = 86400


def cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ALLOW_ORIGINS", "")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_ORIGINS)


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _run_info(row: dict | None, *, now: int) -> RunInfo | None:
    if row is None:
        return None
    stamp = row["finished_at"] or row["started_at"]
    return RunInfo(
        run_id=row["run_id"],
        outcome=row["outcome"],
        finished_at=_iso(row["finished_at"]),
        age_seconds=(now - int(stamp)) if stamp else None,
    )


# --------------------------------------------------------------------------- #
# liveness
# --------------------------------------------------------------------------- #
def liveness(app: FastAPI) -> tuple[HealthResponse, int]:
    """The database is reachable and the schema answers. No job state is involved."""
    path = Path(app.state.db_path)
    now = _now()
    db = DbHealth(ok=False)

    if path.exists():
        try:
            conn = connect(path)
            try:
                conn.execute("PRAGMA query_only = ON")
                db = DbHealth(ok=True, size_mb=repo.size_mb(conn), **repo.counts(conn))
            finally:
                conn.close()
        except (sqlite3.Error, RuntimeError):
            db = DbHealth(ok=False)

    return (
        HealthResponse(
            ok=db.ok,
            status="live" if db.ok else "unavailable",
            version=VERSION,
            db=db,
            generated_at=_iso(now) or "",
        ),
        200 if db.ok else 503,
    )


# --------------------------------------------------------------------------- #
# ingestion freshness
# --------------------------------------------------------------------------- #
def ingestion(conn: sqlite3.Connection, *, now: int) -> IngestionHealth:
    """Per-stage freshness with an explicit reason. Stale ingestion is never healthy."""
    latest = {row["job"]: row for row in repo.latest_runs(conn)}
    completed = {row["job"]: row for row in repo.last_completed_runs(conn)}
    outcomes = repo.run_outcomes_since(conn, now - DAY)

    jobs: dict[str, JobHealth] = {}
    reasons: list[str] = []

    for job, interval in EXPECTED_INTERVALS.items():
        success = completed.get(job)
        last = latest.get(job)
        age = (now - int(success["finished_at"] or success["started_at"])) if success else None

        status = "fresh"
        reason: str | None = None
        if success is None:
            status = "missing"
            reason = f"No {job} run has produced data yet."
        elif last is not None and last["outcome"] == "failed":
            # A failed stage wrote nothing useful: that is a failure, never a degraded stage.
            status = "failing"
            reason = f"The latest {job} run failed."
            if age is not None and age > interval:
                reason += f" The last complete run was {age // 60} minutes ago."
        elif last is not None and last["outcome"] == "partial":
            # P8: a partial run reached the source and wrote rows. The rest of its work is retried
            # on the stage's interval, so this is recoverable and is reported as ``degraded``
            # instead of ``failing``: the two need different reactions.
            status = "degraded"
            detail = (last.get("error") or "").strip()
            reason = f"The latest {job} run was partial" + (f": {detail}." if detail else ".")
            reason += " It wrote data and will retry, so the stage is recoverable, not failing."
            if age is not None and age > interval:
                reason += f" The last complete run was {age // 60} minutes ago."
        elif age is not None and age > interval:
            status = "stale"
            reason = (
                f"{job} last completed {age // 60} minutes ago; the interval is "
                f"{interval // 60} minutes."
            )

        if reason is not None:
            reasons.append(reason)

        jobs[job] = JobHealth(
            job=job,
            interval_seconds=interval,
            status=status,
            last_completed=_run_info(success, now=now),
            last_run=_run_info(last, now=now),
            age_seconds=age,
            reason=reason,
        )

    statuses = {item.status for item in jobs.values()}
    ok = statuses <= {"fresh", "degraded"}
    if statuses <= {"fresh"}:
        overall = "healthy"
    elif statuses & {"missing", "failing"}:
        overall = "failing"
    elif statuses & {"stale"}:
        overall = "stale"
    else:
        overall = "degraded"

    return IngestionHealth(
        ok=ok,
        status=overall,
        reasons=reasons,
        jobs=jobs,
        failed_runs_24h=sum(item.get("failed", 0) for item in outcomes.values()),
        partial_runs_24h=sum(item.get("partial", 0) for item in outcomes.values()),
        generated_at=_iso(now) or "",
    )


def create_app(db_path: str | Path | None = None) -> FastAPI:
    """Build the app. ``db_path`` wins over ``DB_PATH``, which wins over ``var/rigzy.db``."""
    app = FastAPI(
        title="Rigzy API",
        version=VERSION,
        description="Read-only launch metrics and cohort benchmarks. Less hype. More evidence.",
    )
    app.state.db_path = Path(db_path) if db_path is not None else configured_db_path()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
        max_age=600,
    )

    app.include_router(tokens_router)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.body(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": "The request did not match the expected shape.",
                }
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(sqlite3.Error)
    async def _database_error(_: Request, exc: sqlite3.Error) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "DATABASE_ERROR",
                    "message": "The database could not answer this request.",
                }
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/health", response_model=HealthResponse, tags=["meta"])
    def health_endpoint(response: Response) -> HealthResponse:
        payload, status = liveness(app)
        response.status_code = status
        response.headers["Cache-Control"] = "no-store"
        return payload

    @app.get("/healthz", response_model=HealthResponse, include_in_schema=False)
    def health_alias(response: Response) -> HealthResponse:
        return health_endpoint(response)

    @app.get(
        "/health/ingestion",
        response_model=IngestionHealth,
        tags=["meta"],
        dependencies=[Depends(open_db)],
    )
    def ingestion_endpoint(request: Request, response: Response) -> IngestionHealth:
        payload = ingestion(request.state.db, now=_now())
        response.status_code = 200 if payload.ok else 503
        response.headers["Cache-Control"] = "no-store"
        return payload

    @app.middleware("http")
    async def _cache_headers(request: Request, call_next):
        response = await call_next(request)
        if request.method == "GET" and request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", CACHE_CONTROL)
        return response

    return app


app = create_app()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app", description="Rigzy read API")
    parser.add_argument("--db", default=None, help="database path (default: DB_PATH or var/rigzy.db)")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="port (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="reload on file change (development)")
    args = parser.parse_args(argv)

    try:
        import uvicorn
    except ModuleNotFoundError:  # pragma: no cover - dependency guard
        print("backend.app: uvicorn is not installed (pip install -r requirements.txt)", file=sys.stderr)
        return 1

    uvicorn.run(
        "backend.app:app" if args.reload else create_app(args.db),
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
