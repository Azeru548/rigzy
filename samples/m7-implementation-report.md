# M7 implementation report

**Date:** 2026-12-10
**Scope:** read-only API + Next.js frontend. No scheduler, deployment, wallet or prediction work.

## What exists

| Layer | Path | Content |
|---|---|---|
| API app | `backend/app.py` | FastAPI factory, CORS, one error body, `/health` (and `/healthz` alias), `Cache-Control` on API reads |
| API routes | `backend/api/routes_tokens.py` | `GET /api/tokens/{mint}`, `/metrics`, `/benchmarks` |
| API models | `backend/api/schemas.py` | typed responses; `value` is `null` unless the status is `COMPUTED` |
| API plumbing | `backend/api/deps.py`, `backend/api/errors.py` | query-only connection per request; stable error codes |
| Read SQL | `backend/db/repo.py` | every statement the API runs, parameterized |
| Frontend | `frontend/app`, `frontend/components`, `frontend/lib` | landing + search, analysis page, loading/error/not-observed states |
| Tests | `backend/tests/test_api.py` | 17 API tests |

## Endpoints

| Route | Success | Failures |
|---|---|---|
| `GET /health` | 200 with db counts, job freshness, `stale` | 503 when the database is missing or the last observe run is over 2 hours old |
| `GET /api/tokens/{mint}` | 200 identity, launch time and age, canonical pool, pool counts, history completeness, freshness | 422 `INVALID_MINT`, 404 `TOKEN_NOT_OBSERVED` |
| `GET /api/tokens/{mint}/metrics` | 200 price 1h/6h/24h/7d, entry price, volume decay + components, inactivity + bucket counts | same 422/404 |
| `GET /api/tokens/{mint}/benchmarks` | 200 per horizon: level, peers, percentile, quartiles, snapshot time, or the reason there is none | same 422/404 |

## Verified against the live database

Database: `var/m2_discovery.db` (59 tokens, 270 metric rows, 55 cohort snapshots). API on
`127.0.0.1:8000`, frontend production server on `127.0.0.1:3000`.

| Check | Result |
|---|---|
| `GET /health` | 200, `tokens 59`, `metrics 270`, `snapshots 55`, `stale true` (last discover is 2 days old), `reasons []` |
| Landing `/` | 200, 12,794 bytes, tagline present, one search input |
| Token page `/token/HaPNB…pump` (LAURA) | 200, 49,612 bytes; `461.6%` 1h, `520.0%` 6h, `-95.2%` 24h |
| 7d tile | renders `not yet available` with the note “needs 2026-12-14T01:45:46Z …”, no number |
| 6h cohort | `INSUFFICIENT_SAMPLE`, “n of 20 launches” progress bar, no percentile |
| 1h cohort | percentile 88, level WEEK, 32 computed peers, quartiles present |
| Invalid mint `/token/not-a-mint` | 200 page with “That is not a Solana mint address.” |
| Unknown mint `/token/HHH…` | 200 page with “Rigzy has not observed this mint.” |
| CORS preflight | `access-control-allow-origin: http://localhost:3000` |

Layout checks in the browser DOM (Chromium, landing page): at 1440 px and at 390 px the page
has no horizontal overflow (`scrollWidth 375` at `innerWidth 390`), and the search input and
button stack vertically below 560 px.

## Tests and build

| Check | Result |
|---|---|
| `pytest -q` (whole suite) | **358 passed**, 0 failed |
| API tests | 17 passed |
| `npm run typecheck` | exit 0 |
| `npm run build` | compiled and prerendered, exit 0 (`/` static, `/token/[mint]` dynamic, 107 kB first load) |

## Not verified

* **No screenshots.** The Desktop browser window was not drawn while the checks ran, so the page
  could not be captured; the rendered HTML and the DOM measurements above are the evidence.
* **No visual review of the error page or the loading skeleton.** Both compile and are wired, but
  they were not rendered in a visible window.
* The production server was checked at one moment; no soak or load test was run (that is M8).
