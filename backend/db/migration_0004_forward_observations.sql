-- Rigzy migration 0004 (P2): forward trading-flow and reserve observations.
--
-- WHY TWO TABLES. Rollings flow and reserve are different facts with different natural keys:
-- a flow row is one rolling window (m5…h24) at one observation, a reserve row is a single value
-- at one observation. Keeping them apart means the reserve series is complete even on a body that
-- carries no transactions block, and the flow table never repeats a reserve value six times.
--
-- WHY observed_ts IS THE KEY. It is the instant the response body was fetched, which is the
-- instant the rolling windows describe. Re-processing the same cached page (a cache hit, a retry,
-- a rerun) produces the same observed_ts and therefore the same primary key, so a duplicate
-- cannot be appended. retrieved_at is our clock and is a separate column (rule R11).
--
-- WHY source IS STORED. Four feeds can surface one pool (new_pools, megafilter, trending_pools,
-- token_pools). The reader must be able to tell which body produced an observation.
--
-- These are new tables: no existing table is rebuilt, altered or copied, so every stored row of
-- the P1 database survives the migration untouched.

CREATE TABLE pool_flow_snapshot (
  pool_address    TEXT NOT NULL REFERENCES pool(address) ON DELETE CASCADE,
  observed_ts     INTEGER NOT NULL,
  window          TEXT NOT NULL CHECK (window IN ('m5','m15','m30','h1','h6','h24')),
  buys            INTEGER CHECK (buys IS NULL OR buys >= 0),
  sells           INTEGER CHECK (sells IS NULL OR sells >= 0),
  buyers          INTEGER CHECK (buyers IS NULL OR buyers >= 0),
  sellers         INTEGER CHECK (sellers IS NULL OR sellers >= 0),
  unique_traders  INTEGER CHECK (unique_traders IS NULL OR unique_traders >= 0),
  volume_usd      REAL CHECK (volume_usd IS NULL OR volume_usd >= 0),
  fdv_usd         REAL CHECK (fdv_usd IS NULL OR fdv_usd >= 0),
  market_cap_usd  REAL CHECK (market_cap_usd IS NULL OR market_cap_usd >= 0),
  base_price_usd  REAL CHECK (base_price_usd IS NULL OR base_price_usd >= 0),
  source          TEXT NOT NULL,
  retrieved_at    INTEGER NOT NULL,
  PRIMARY KEY (pool_address, observed_ts, window)
) WITHOUT ROWID;

CREATE INDEX idx_pool_flow_lookup ON pool_flow_snapshot(pool_address, observed_ts);

CREATE TABLE pool_reserve (
  pool_address  TEXT NOT NULL REFERENCES pool(address) ON DELETE CASCADE,
  observed_ts   INTEGER NOT NULL,
  reserve_usd   REAL NOT NULL CHECK (reserve_usd >= 0),
  source        TEXT NOT NULL,
  retrieved_at  INTEGER NOT NULL,
  PRIMARY KEY (pool_address, observed_ts)
) WITHOUT ROWID;

CREATE INDEX idx_pool_reserve_lookup ON pool_reserve(pool_address, observed_ts);
