# data/feasibility — Phase 0 artifacts

Sanitized output of `scripts/coingecko_spike.py` and `scripts/history_probe.py`.
No API key appears in any file here; `requests.jsonl` stores URLs with credential
query params stripped, and `tx_hash` values are truncated in CSV samples.

## analyst/ — primary dataset (CoinGecko Pro API, Analyst plan)
Collected 2026-12-07. 112 requests (109 x 200, 3 x 400), 12 Solana pools across
5 age buckets, 248s wall clock.

| File | Contents |
|---|---|
| `pool_sample.csv` | sampled pools: address, DEX, `pool_created_at`, age, reserve, 24h volume, discovery source |
| `coverage.csv` | per pool: daily/hourly candle counts, first-candle gap vs creation, `stop_reason`, trade slice bounds, liquidity event count |
| `metrics_feasibility.csv` | the evidence table: per pool x metric, status + value + note |
| `ohlcv_daily.csv`, `ohlcv_hourly.csv` | extracted candles (`[ts, o, h, l, c, volume]` unpacked) |
| `trades_sample.csv` | sanitized trade rows |
| `token_pool_map.csv` | mint -> pools (multi-pool / dedupe evidence) |
| `requests.jsonl` | every request: path, params, status, latency, item count, error |
| `run_manifest.json` | args, status counts, errors, metric status summary |
| `probe_<pool>.json`, `probe_summary.json` | depth tests: skip-empty vs `include_empty_intervals`, hourly paging to creation, `trades/range` ordering, liquidity events |
| `raw/sample_*.json` | sanitized sample responses (new_pools, pool detail, ohlcv, trades, pool_info, token_info) |

## public_keyless/ — control run (no API key)
Same script, `--backend public` (`api.geckoterminal.com/api/v2`). Kept for contrast:
history is capped at ~6 months and the mirror logs 13 x 429 at a 2.05s interval,
which is why the keyed Analyst run is the authoritative dataset.

## Status vocabulary in `metrics_feasibility.csv`
`COMPUTED` — value derived from observed data.
`COMPUTED_TAIL_SLICE` — computed, but only over the newest slice returned (endpoint is newest-first).
`COMPUTED_LAUNCH_WINDOW` — computed and the slice starts within 1h of `pool_created_at`.
`GAP` — the needed candle/trade is absent.
`NOT_YET_ELAPSED` — pool too young for the horizon at collection time.
`NOT_COMPUTABLE` — structurally undefined (e.g. day+1 volume is zero).
`NOT_COMPUTABLE_ON_PLAN` — requires historical series the plan/endpoint does not expose.
`PARTIAL` — a proxy only (e.g. net liquidity events, not a reserve ratio).
`ROLLING_ONLY` — only a now-relative window exists, not a launch-relative one.

Re-run instructions are in `research/PHASE_0_DATA_FEASIBILITY.md` §2.
