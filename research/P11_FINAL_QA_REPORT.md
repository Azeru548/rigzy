# P11 — Final Product Verification

Date: 2026-12-14. Scope: end-to-end verification of the read product (API + frontend) against a
copy of the P9 database, before hackathon deployment.

## Setup

| Item | Value |
|---|---|
| Live database | `var/soak/m8_soak.db` (read-only, never modified) |
| Source backup | `var/soak/backups/manual-pre-p9.db` |
| QA copy | `var/p11_qa.db` (sqlite3 backup API, deleted after the run) |
| Backend | `python -m backend.app --db var/p11_qa.db --port 8012` |
| Frontend, dev | `API_BASE_URL=http://127.0.0.1:8012 npm run dev` (port 3000) |
| Frontend, production | same env, `npm run build` then `npm run start` |
| Copy contents | 239 tokens (213 `OBSERVING`, 26 `EXCLUDED`), 2,126 metric rows, 325 cohort snapshots, 2,616 flow rows |

No provider call, no ingestion, no scheduler run, no write to the live database, no deployment.

## What was tested

### Landing page and search
* `/` renders at desktop size: title, lede, three method steps, five "what this is not" items,
  footer. Verified in a browser screenshot and in the text tree.
* Search form: base58 validation, empty-input message, invalid-input message, `aria-invalid` and
  `role="alert"` wiring. The submit path pushes `/token/<mint>`.
* The landing page makes no claim the data cannot support: it says a status is not a zero, that
  no liquidity history is back-filled, and that a percentile needs 20 peers.

### Mint addresses
| Case | Result |
|---|---|
| Valid mint, observed (`HLXa8…pump`) | page 200, all sections with values |
| Valid mint, unknown (`So111…112`) | `404 TOKEN_NOT_OBSERVED` from the API; page renders "Rigzy has not observed this mint" |
| Invalid string (`not-a-mint`) | `422 INVALID_MINT` from the API; page renders "That is not a Solana mint address" |

### Token identity and canonical pool
* Identity block: symbol, name, mint, launch time, age, launch day, DEX, quote class/symbol, pool
  counts (canonical/sibling/expansion), last observed, observation count.
* `HLXa8…pump`: canonical pool `8J8PNi7n…TwWQ`, pumpswap, SOL quote, 28 pools (1/22/5). The pool
  block states "current snapshot, not at launch" and a read time, so the reserve is not read as a
  launch value.
* A truncated token (`4it4au…`) shows the incomplete-history banner with its reason and the
  `pool_list_truncated` flag text, plus 80 pools marked as a floor.

### Price and candle-derived metrics
* `HLXa8…pump`: 1h 375.8 %, 6h 599.0 %, 24h 502.8 %, 7d measured; entry open and its bucket are
  printed under the tiles.
* Status-only tokens never show a number: `232w7m8D…` renders `GAP` as "data gap" on 24 tiles,
  `F8qwE87…` renders `UNAVAILABLE` as "API coverage missing". No `NaN`, no `undefined`, no 0.
* Candle analytics (intraday range, volatility, max drawdown, time to peak) render with their
  components and bucket counts.

### Trading flow and cross-pool analytics
* Flow block renders h1/h6/h24 windows, buy share, unique traders, volume, coverage (observations,
  first/latest), FDV, market cap, base price, and the reserve-since-first-observation block.
* Cross-pool block renders the summed windows, pools observed of total, largest pool share, the
  launch pool alone, per-pool contributions and recent periods.
* Both blocks state that collection is forward-only. A token with no stored flow shows the
  explicit "nothing stored yet" message instead of zeros (`F8qwE87…`).

### Historical benchmarks and cohort comparisons
* `HLXa8…pump`: "Historical benchmarking" ranks 1h/6h/24h with percentile, median, p25–p75 and
  peer count; "Cohort comparison" shows the frozen hourly snapshot (86th percentile, p25 −29.5 %,
  median −0.1 %, p75 40.4 %, p90 666.6 %, level `MONTH`, 79 of 196 peers measured) with the
  p25–p75 band chart and the excluded-by-status counts.
* The page states that the two peer counts can differ and why (frozen snapshot vs current values),
  so the difference is not a silent contradiction.
* 7d shows `ACCUMULATING` with "0 of 20 peers", never a placeholder value.
* `INSUFFICIENT_SAMPLE` tokens (`2LHeT1…`, `4it4au…`) show "too few peers" with the counts.

### Missing, insufficient and stale data
* Stale data: every page shows "These values are not current" with the last observe run and its
  age, because the copy is two days old.
* `NOT_YET_ELAPSED`, `GAP`, `UNAVAILABLE`, `INSUFFICIENT_WINDOW`, `UNDEFINED_BASIS` all render as
  text through `StatusBadge` and the coverage table; the table also prints scope, bucket, retrieved
  and computed time per row.

### API unavailable and error states
* Backend stopped: an uncached token page renders "The launch data could not be read." with a
  working "Try again" link and the "nothing was invented" statement, HTTP 200 in-page instead of
  a bare 500.
* Backend restarted: the same page loads normally.
* `/health` → 200 `live` with token/metric/snapshot counts and size.
* `/health/ingestion` → 503 `stale` with per-stage reasons, and `resolve` reported as `degraded`
  rather than `failing` (the P8/P10 change is live in the response).

### Layout and visual review

The token page and the landing page were opened in the Desktop browser panel and reviewed by eye at
1440 × 900 (desktop), 900 × 900 (tablet) and 390 × 844 (phone), against the production server.

**Desktop, 1440 wide.** Header, identity block (`Suzy`, `OBSERVING`, `CONFIDENCE HIGH` badges on
the right), the facts grid in four columns, the stale banner, the flag line and the four price
tiles in one row. The tiles sit at 190 px each, which is tight: the note under each value wraps to
four or five short lines. It is readable, but the long entry/target note inside a 190 px tile is
the busiest text on the page.

**Tablet, 900 wide.** The price grid drops to two columns (CSS `max-width: 900px`), so 1h and 6h
share a row. The facts grid keeps four columns and the `Pools` value wraps to two lines, which
makes that row taller than its neighbours. No overlap, no clipping.

**Phone, 390 wide.** The header wraps to two lines, the identity stacks the symbol above the two
badges, the facts become one per row, and the price grid is one column: all four tiles measured
343 px wide, so 1h, 6h, 24h and 7d stack. The quantity is large, the status pill is right-aligned
on the label row, and the note wraps without clipping. The historical benchmarking block puts the
label and value on one row and the detail below. The cohort panel collapses its 110 px label
column, so the horizon and badge take one row and the percentile, quartiles and chart follow. The
coverage table keeps its 680 px width inside a 343 px wrapper and scrolls sideways with a visible
scrollbar, so the page itself never scrolls sideways (`scrollWidth` 375 in a 390 viewport, and no
element reports an internal overflow).

**Charts.** The cohort range chart draws the p25–p75 band, the median line and the marker for this
launch, with the axis endpoints printed at each end. When one outlier stretches the axis (here
−100 % to 2245 %), the band compresses into a thin dark segment near the left edge. It is truthful
and legible, but the band is small when the distribution is skewed; the numbers above it carry the
real information.

**Search form.** Typing `not-a-mint` and pressing Enter shows the red border, the red message and
`role="alert"`; typing a valid mint navigates to `/token/<mint>` and the page loads.

**Console.** No JavaScript errors. Only `preload` warnings for a CSS file and the aborted requests
caused by the reviewer's own navigations.

One display quirk seen here: the inactivity panel prints "buckets observed 25 / buckets expected
24". That is the documented spec rule (a launch inside an hour puts 25 buckets in a 24-hour
window, and the divisor is the buckets the window holds), not an off-by-one, but the two numbers
look contradictory on the page.

### Production mode
* `npm run build`, then `npm run start` with the same `API_BASE_URL`: `/` 200, token page 200 with
  all sections, unknown and invalid mint pages 200, no stderr output.

## Defects found and fixes applied

### P11-1 — Intermittent 500 on a valid token page (blocking, fixed)

**Symptom.** The first browser load of a token page stayed on the "Loading launch…" skeleton and
the backend logged `500 Internal Server Error` for one of the three parallel requests. Repeated
loads could hit it again.

**Cause.** `sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that
same thread.` FastAPI runs a sync dependency, the endpoint and the dependency's cleanup on
threadpool threads it picks independently, so `open_db` opened the connection on one thread and
the route read it on another. One page load makes three parallel requests, which is enough to hit
it.

**Fix.** `backend/api/deps.py` opens the per-request connection with `check_same_thread=False`.
One connection serves exactly one request, one statement at a time, so it is never used
concurrently; only the thread check was wrong.

**Proof.** 30 concurrent requests across the three token routes: **30/30 HTTP 200**. The token page
then rendered on the first try, and the 7-day ACCUMULATING cohort and the truncated-history banner
both appeared.

**Regression test.** `backend/tests/test_api.py::test_a_request_connection_is_not_bound_to_one_thread`
opens the dependency in one thread, reads in a second and closes in a third.

### P11-2 — Production build corrupted while the dev server ran (operational, fixed by rebuilding)

`npm run build` was started while `next dev` was still writing `.next`. `next start` then returned
500 for every route with `Cannot find module './477.js'`. Deleting `.next` and rebuilding with no
dev server running gave a clean production server. This is not a code defect, but it is a trap
worth knowing: always build with the dev server stopped.

## Non-blocking findings (not fixed)

* **Unknown and invalid mint pages return HTTP 200.** The message is correct and no data is
  invented, but the status code is a soft 404. Fixing it needs either `notFound()` (which would
  replace the tailored page with the generic one) or middleware; neither is worth the risk now.
* **Dev-only warning.** Next.js logs a cross-origin warning when the app is opened through
  `127.0.0.1` instead of `localhost` in dev. Production does not show it.
* **Ingestion health is 503 on this copy.** Correct: the copy is two days old. It will read
  `healthy` only after a live cycle runs.
* **Casing.** The history banner prints the reason code as `POOL_LIST_TRUNCATED` while the flag
  line prints `pool_list_truncated`. Cosmetic, two different identifiers.

## Remaining limitations

* The browser panel attached only after the preview was registered against the running server,
  and screenshots sometimes returned the previous frame while the window was hidden. Every
  section was seen at least once, but a few were captured scaled down, so fine typography was
  judged from the section structure and the 390 px and 900 px captures rather than every pixel.
* The inactivity panel's "25 observed / 24 expected" needs a one-line footnote before a judge asks
  about it; the number is correct under spec §7.4.
* No live provider data was fetched, so nothing here proves the ingestion cycle, only the read
  product on stored data. The store is also two days old, so every page currently shows the stale
  banner.
* The 7d price value exists for one token only; the 7d cohort is `ACCUMULATING` for everyone. That
  is the clock, not a defect.

## Test results

| Check | Result |
|---|---|
| Backend suite | **539 passed**, 1 deprecation warning (httpx/starlette) |
| Schema validator | `ALL DDL AND INVARIANTS OK` |
| Frontend typecheck | exit 0 |
| Frontend production build | exit 0 |
| Production server (`next start`) | `/` 200, token 200, unknown 200, invalid 200, no stderr |
| Concurrent API load | 30 requests across three routes, 30 × 200 |
| Visual review | token page at 1440, 900 and 390 wide; landing page at 390 and 1440 |
| Console errors in the browser | none; CSS preload warnings only |

## Verdict

**READY FOR DEPLOYMENT.**

The one blocking defect (intermittent 500 on valid token pages under the page's own parallel
requests) is fixed, tested and verified under concurrent load. Every data state renders as a
status with a reason, no page fabricates a value, and the production build serves correctly.

Before the demo: run one live ingestion cycle so the freshness banner and `/health/ingestion` are
not stale. The layouts were checked at desktop, tablet and phone widths and need no change.
