"""M7 — the read-only FastAPI application (architecture §1, §3).

One process, one SQLite file, no writes. The app adds three things to the routes:

* a single error body for every failure (``{"error": {code, message}}``);
* CORS limited to an explicit allowlist, because the frontend is a different origin;
* ``Cache-Control`` on API reads, matching the frontend's ``revalidate`` window.

``/health`` reports database reachability and job freshness. It never returns a path, a key or a
request-ledger total: those are operational details, not product data.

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

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.errors import ApiError
from backend.api.routes_tokens import router as tokens_router
from backend.api.schemas import VERSION, DbHealth, HealthResponse, RunInfo
from backend.config import db_path as configured_db_path
from backend.db import repo
from backend.db.connect import connect

#: Local development origins; override with a comma-separated list in production.
DEFAULT_ORIGINS = ("http://localhost:3000", "http://127.0.0.1:3000")

#: An observe run older than this means the accumulation stopped (architecture §3.6).
OBSERVE_STALE_SECONDS = 2 * 3600

#: A discover run older than this is a soft "stale" banner, not a failure.
DISCOVER_STALE_SECONDS = 90 * 60

CACHE_CONTROL = "public, s-maxage=60, stale-while-revalidate=300"


def cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ALLOW_ORIGINS", "")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_ORIGINS)


def _iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_info(row: dict) -> RunInfo:
    finished = row["finished_at"]
    return RunInfo(
        run_id=row["run_id"],
        outcome=row["outcome"],
        finished_at=_iso(finished),
        age_seconds=(int(datetime.now(timezone.utc).timestamp()) - int(finished)) if finished else None,
    )


def health(app: FastAPI) -> tuple[HealthResponse, int]:
    """Database reachability plus job freshness, with the status code the monitor expects."""
    path = Path(app.state.db_path)
    reasons: list[str] = []
    db = DbHealth(ok=False)
    runs: list[dict] = []

    if not path.exists():
        reasons.append("The database file is missing on this server.")
    else:
        try:
            conn = connect(path)
            try:
                conn.execute("PRAGMA query_only = ON")
                db = DbHealth(ok=True, size_mb=repo.size_mb(conn), **repo.counts(conn))
                runs = repo.latest_runs(conn)
            finally:
                conn.close()
        except (sqlite3.Error, RuntimeError) as exc:
            reasons.append(f"The database could not be read ({type(exc).__name__}).")

    jobs: dict[str, RunInfo] = {}
    for row in runs:
        jobs[row["job"]] = _run_info(row)

    observe = jobs.get("observe")
    if db.ok:
        if observe is None:
            reasons.append("No observe run has been recorded yet.")
        elif observe.age_seconds is not None and observe.age_seconds > OBSERVE_STALE_SECONDS:
            reasons.append("The last observe run is older than two hours.")

    discover = jobs.get("discover")
    stale = discover is None or (
        discover.age_seconds is not None and discover.age_seconds > DISCOVER_STALE_SECONDS
    )

    ok = db.ok and not reasons
    return (
        HealthResponse(
            ok=ok,
            version=VERSION,
            db=db,
            jobs=jobs,
            stale=stale,
            reasons=reasons,
            generated_at=_iso(int(datetime.now(timezone.utc).timestamp())) or "",
        ),
        200 if ok else 503,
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
        allow_methods=["GET"],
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
        payload, status = health(app)
        response.status_code = status
        response.headers["Cache-Control"] = "no-store"
        return payload

    @app.get("/healthz", response_model=HealthResponse, include_in_schema=False)
    def health_alias(response: Response) -> HealthResponse:
        return health_endpoint(response)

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

    target = f"{Path(args.db).as_posix()}" if args.db else str(configured_db_path())
    os.environ.setdefault("RIGZY_APP_DB", target)
    uvicorn.run(
        "backend.app:app" if args.reload else create_app(args.db),
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
