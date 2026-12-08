# data/phase1 — Phase 1 artifacts

Sanitized output of `scripts/phase1_cohorts.py`, `scripts/phase1_token_recall.py` and
`scripts/phase1_probes.py`. No API key appears here; `requests.jsonl` records URLs with
credential params stripped (`_sanitize_url` in `scripts/coingecko_spike.py`). Phase 0
artifacts in `data/feasibility/` were not modified.

Collected 2026-12-07 on the CoinGecko Pro API, Analyst plan (`x-cg-pro-api-key`),
network id `solana`.

## Aggregate run — `scripts/phase1_cohorts.py`

148 requests, 148 x `200`, 0 errors, 295.8s. Discovery 13 calls / 239 unique pools;
coverage 60 tokens x 2 calls (hour window + day window from creation).

| File | Contents |
|---|---|
| `candidates.csv` | every discovered pool: base/quote mints, major flags, launched mint + direction, current reserve/volume, `category`, `exclusion_reason`, `age_band`, duplicate/canonical links |
| `dedupe_groups.csv` | one row per launched mint: pool count, earliest pool + timestamp, sibling vs later pools, DEXes |
| `coverage.csv` | one row per measured token: candle counts, `data_state`, per-metric status + value, volume by day, inactivity window |
| `token_expansion.csv` | the 15-mint token->pools expansion sample used for recall |
| `requests.jsonl` | every request: path, params, status, latency, item count, error |
| `run_manifest.json` | args, status counts, categories, metric coverage, age bands, corrections |
| `raw/sample_candidates.json` | two sanitized pool objects as returned |

## Token recall probe — `scripts/phase1_token_recall.py`

29 requests, 29 x `200`. 12 mature mints, 159 pools, 1 count-as-floor (a token with >=80 pools).

| File | Contents |
|---|---|
| `token_recall_mature.csv` | per mint: `pools_found`, `count_is_floor`, `pages_fetched`, `inactive_only_extra_pools`, earliest pool vs discovery's pool |
| `token_recall_summary.json` | totals + the same rows |

## Endpoint probes — `scripts/phase1_probes.py`

16 requests, 16 x `200`.

| File | Contents |
|---|---|
| `probe_minute.json` | minute (agg 1, 5) and second OHLCV depth + whether page 2 reaches creation |
| `probe_token_wide.json` | `tokens/{mint}/ohlcv/{hour,day}`, `tokens/{mint}/trades`, `tokens/{mint}/trades/range` |
| `probe_megafilter.json` | `pools/megafilter` page 1/3 creation timestamps, plus a filtered query |
| `probe_empty_intervals.json` | same launch window with and without `include_empty_intervals` |
| `probe_index.json` | all probe results + request ledger summary |

## Status vocabulary (`coverage.csv`)

`COMPUTED` — value derived from observed candles.
`NOT_YET_ELAPSED` — the horizon (plus one closed bucket) has not passed.
`INSUFFICIENT_WINDOW` — fewer than 12 hourly buckets exist (inactivity is meaningless).
`GAP` — the window is mature but the horizon bucket is absent from a series that exists.
`UNAVAILABLE` — request failed or the series came back empty (never counted as zero).
`NOT_COMPUTABLE_NO_DAY1_VOLUME` — day+1 volume is zero, so a ratio is undefined.

## `data_state` vocabulary

`OBSERVED_ACTIVITY` — series present, at least one hour with volume > 0.
`OBSERVED_NO_ACTIVITY` — series present, every hour has volume == 0.
`EMPTY_SERIES` — request succeeded, no candles returned.
`UNAVAILABLE_COVERAGE` — request failed.

Reproduce: `research/PHASE_1_COHORT_VALIDATION.md` §2.
