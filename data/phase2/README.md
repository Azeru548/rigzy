# Phase 2 evidence — pre-build checks

Artefacts produced by `scripts/phase2_prebuild.py` before any MVP code was written. They resolve the three
open questions carried out of Phase 1 (`research/PHASE_2_MVP_SPEC.md` §11):

1. is token-wide OHLCV numerically equivalent to canonical-pool OHLCV (§11.1);
2. does the API expose credit/rate consumption per request (§11.2);
3. what is the real throughput and 429 threshold under the Analyst entitlement (§11.3).

Nothing in this directory is a plan — every number is a measured response from one session.

## Files

| File | Check | What it holds |
|---|---|---|
| `equivalence.csv` | A | One row per token: verdict, candle counts, overlap, first-bucket delta, median/max relative close difference, exact-match %, volume ratio, for hourly and daily series |
| `equivalence_summary.json` | A | Per-token detail: the mismatching buckets, pool/mint, windows requested, call count |
| `limits_headers.json` | B | The complete response-header set from four probe endpoints (`/ping`, pool detail, pool OHLCV, token pools), plus which usage-like fields were searched for and not found |
| `limits_burst.json` | C | The 32-worker / 240-request burst: elapsed, achieved rps, status counts, latency median/p95 |
| `limits_summary.json` | C | All three throughput configurations (sequential, 12 workers, 32 workers) with the documented-limit comparison |

## Reproduce

```bash
set -a; . ./.env; set +a
python -u scripts/phase2_prebuild.py --check all \
  --out data/phase2/prebuild --limit 8 --burst 160 --workers 12
```

`--check all` runs A, B and C. The equivalence check selects the 8 tokens with the most pools from a fresh
discovery pass, then fetches `tokens/{mint}/ohlcv/{hour,day}` and `pools/{pool}/ohlcv/{hour,day}` over
`[t0, min(t0+8d, now)]` with `include_empty_intervals=true`. The burst check is the only one that consumes
meaningful quota: 480 requests total across the three configurations.

## Result in one line each

* **A — conditionally adopted.** 8 tokens, 32 calls, no missing candles. 6/8 bit-identical (close and volume);
  2/8 (Blip, ACR) differ by ≤ 0.65% on close and ≤ 0.01% on volume. Token-wide volume equals the primary pool's
  volume rather than summing pools, so volume aggregation is *not* available from the token series. Decision:
  token series for price, pool series for pool-scoped volume and inactivity, 1% mismatch gate with pool fallback.
* **B — `[UNKNOWN]`, contained.** No credit, rate or quota header exists: only CDN/security/timing headers.
  Decision: assume 1 credit per request, cap by call count (≤1,200/h, ≤12,000/day), reconcile weekly.
* **C — measured to the practical ceiling.** 0.80 rps sequential, 2.27 rps at 12 workers, 2.88 rps at 32
  workers, with median latency rising 1.2 s → 5.2 s → 10.8 s. **Zero 429s in 480 requests**; the documented
  500/min was never approached because throughput is latency-bound. Decision: 8 workers, ≤2.5 rps, 20 s read
  timeout.

## Caveats

* One session, one host. Repeat runs may differ; the conclusions (equivalence gate, 1:1 credit assumption,
  latency-bound throughput) are chosen to be robust to variation, not to depend on these exact numbers.
* The key expires **2026-12-31**; these artefacts are dated evidence, not a live capability check.
* Freshness: `equivalence.csv` rows reference tokens that are now older than the 8-day window used; re-running
  picks new tokens, so the verdict set will differ even if the conclusion holds.
