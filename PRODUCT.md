# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary user: a Solana trader or researcher who follows token launches. They check one token fast, often on mobile, and need a clear read in under 30 seconds: is this launch real, active, and normal for its age?

## Product Purpose

Rigzy is Solana token-launch intelligence. It watches new Solana pools, finds the real launch pool for each token, tracks price and activity over time, and compares each token against tokens of the same age (its cohort). Success means the user can paste a mint address and trust the report: no invented numbers, no stale data passed off as fresh.

## Positioning

Rigzy reports launch age from the canonical (earliest) pool, corrects that age when an earlier pool is found, and scores a token against an age cohort instead of the whole market. A generic price app cannot copy that claim without the same discovery, resolution, and cohort pipeline.

## Operating Context

Read-only web app. Two pages: home with mint search, and a token analysis report at `/token/<mint>`. Wallets, trading, and predictions are out of scope. Data comes from CoinGecko onchain endpoints through a scheduled pipeline (discover, resolve, observe, cohort snapshot).

## Capabilities and Constraints

- Mint search with validation; invalid or unknown mints get honest error states, never fake data.
- Token report: identity, launch age, metrics with cohort comparison, activity flags, status.
- Pipeline freshness is observable through the API health endpoints; a stale pipeline must say so.
- No sign-in, no database writes from the browser, no trading.

## Brand Commitments

Name: Rigzy. Redesign direction chosen by the user on 2026-12-10: clean light lab-report look, same pages, data, and search. Keep all pages, data, and search exactly as they are functionally.

## Evidence on Hand

Real data only: the local database (`var/m2_discovery.db`, soak copy `var/soak/m8_soak.db`), run reports in `samples/`. No testimonials, customers, or benchmarks exist; future work must not invent them.

## Product Principles

1. Numbers first, decoration second. The report must scan in seconds.
2. Honest states: unknown, stale, and failed data say so plainly.
3. Age-relative truth: every metric is read against its cohort, not the open market.
4. No hype: no trading prompts, no price predictions, no invented claims.

## Accessibility & Inclusion

Keyboard-operable search and links, visible focus, readable contrast, works at 390 px and 1440 px. No product-specific standard was set beyond that.
