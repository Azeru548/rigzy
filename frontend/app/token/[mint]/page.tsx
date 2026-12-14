import type { Metadata } from "next";
import Link from "next/link";

import { CohortPanel } from "@/components/CohortPanel";
import { MetricTile } from "@/components/MetricTile";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ApiError,
  getToken,
  getTokenBenchmarks,
  getTokenMetrics,
  resolveToken,
  type Benchmarks,
  type CrossPoolBlock,
  type FlowBlock,
  type Freshness,
  type Metric,
  type OutcomeBenchmark,
  type OutcomesBlock,
  type TokenDetail,
  type TokenMetrics,
} from "@/lib/api";
import { formatAge, formatCount, formatUtc, isValidMint, shortAddress } from "@/lib/format";

import styles from "./token.module.css";

export const revalidate = 60;

interface PageProps {
  params: Promise<{ mint: string }>;
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { mint } = await params;
  return { title: shortAddress(mint, 4, 4) };
}

function NotObserved({ mint, invalid }: { mint: string; invalid?: boolean }) {
  return (
    <main className={`shell ${styles.state}`}>
      <h1 className={styles.stateTitle}>
        {invalid ? "That is not a Solana mint address." : "Rigzy has not observed this mint."}
      </h1>
      <p className={styles.stateBody}>
        {invalid
          ? "A mint is 32 to 44 base58 characters. It never contains 0, O, I or l."
          : "Rigzy tried on-demand discovery for this mint and the provider returned no usable launch pool. Nothing is fabricated to fill the page."}
      </p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <Link className={styles.back} href="/">
        Search another mint
      </Link>
    </main>
  );
}

function ResolveFailure({ mint, message }: { mint: string; message: string }) {
  return (
    <main className={`shell ${styles.state}`} role="alert">
      <h1 className={styles.stateTitle}>On-demand discovery did not complete.</h1>
      <p className={styles.stateBody}>{message}</p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <div className={styles.stateActions}>
        <Link className={styles.stateButton} href={`/token/${mint}`}>
          Try again
        </Link>
        <Link className={styles.back} href="/">
          Back to search
        </Link>
      </div>
    </main>
  );
}

function usd(value: number | null): string {
  if (value === null) return "\u2014";
  return `$${value.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
}

function FlowSection({ flow }: { flow: FlowBlock }) {
  const windows = ["m5", "m15", "m30", "h1", "h6", "h24"].filter((key) => flow.windows[key]);
  const h24 = flow.windows.h24;
  return (
    <section className={styles.section} aria-labelledby="flow">
      <div className={styles.sectionHead}>
        <h2 id="flow">Trading flow (rolling)</h2>
        <p>
          The feed&apos;s own rolling windows at the instant Rigzy read this pool. They are not
          individual trades and not launch-window totals. Collection is forward-only: no value
          exists before the first observation.
        </p>
      </div>

      {!flow.available ? (
        <p className={styles.entryNote}>
          No trading-flow or reserve observation has been stored for this pool yet. Collection
          starts with the next feed read; values from before that instant do not exist and are not
          inferred.
        </p>
      ) : (
        <>
          {h24 ? (
            <div className={styles.grid}>
              <div>
                <span className={styles.componentLabel}>Buy share, 24h rolling</span>
                <p className="mono">
                  {h24.buy_share === null ? "\u2014" : `${(h24.buy_share * 100).toFixed(1)}%`}
                </p>
              </div>
              <div>
                <span className={styles.componentLabel}>Buys / sells, 24h rolling</span>
                <p className="mono">
                  {h24.buys ?? "\u2014"} / {h24.sells ?? "\u2014"}
                </p>
              </div>
              <div>
                <span className={styles.componentLabel}>Unique traders, 24h rolling</span>
                <p className="mono">{h24.unique_traders ?? "\u2014"}</p>
              </div>
              <div>
                <span className={styles.componentLabel}>Volume, 24h rolling</span>
                <p className="mono">{usd(h24.volume_usd)}</p>
              </div>
            </div>
          ) : null}

          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>Rolling windows</span>
              <ul>
                {windows.map((key) => {
                  const row = flow.windows[key]!;
                  return (
                    <li key={key}>
                      <span>{key}</span>
                      <span className="mono">
                        {row.buys ?? "\u2014"} buys / {row.sells ?? "\u2014"} sells /{" "}
                        {usd(row.volume_usd)} / {row.unique_traders ?? "\u2014"} traders
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Coverage</span>
              <ul>
                <li>
                  <span>observations</span>
                  <span className="mono">{flow.observations}</span>
                </li>
                <li>
                  <span>first observed</span>
                  <span className="mono">{formatUtc(flow.first_observed_at)}</span>
                </li>
                <li>
                  <span>latest observed</span>
                  <span className="mono">{formatUtc(flow.observed_at)}</span>
                </li>
                <li>
                  <span>FDV</span>
                  <span className="mono">{usd(h24?.fdv_usd ?? null)}</span>
                </li>
                <li>
                  <span>market cap</span>
                  <span className="mono">{usd(h24?.market_cap_usd ?? null)}</span>
                </li>
                <li>
                  <span>base price</span>
                  <span className="mono">
                    {h24?.base_price_usd != null ? h24.base_price_usd.toPrecision(6) : "\u2014"}
                  </span>
                </li>
              </ul>
            </div>
          </div>

          {flow.reserve ? (
            <div className={styles.components}>
              <div>
                <span className={styles.componentLabel}>Reserve since first observation</span>
                <ul>
                  <li>
                    <span>first</span>
                    <span className="mono">
                      {usd(flow.reserve.first_reserve_usd)} at{" "}
                      {formatUtc(flow.reserve.first_observed_at)}
                    </span>
                  </li>
                  <li>
                    <span>latest</span>
                    <span className="mono">
                      {usd(flow.reserve.last_reserve_usd)} at{" "}
                      {formatUtc(flow.reserve.last_observed_at)}
                    </span>
                  </li>
                  <li>
                    <span>change</span>
                    <span className="mono">
                      {flow.reserve.change_ratio === null
                        ? "not measurable yet"
                        : `${(flow.reserve.change_ratio * 100).toFixed(1)}%`}
                    </span>
                  </li>
                  <li>
                    <span>observations</span>
                    <span className="mono">{flow.reserve.observations}</span>
                  </li>
                </ul>
              </div>
              <div>
                <span className={styles.componentLabel}>What this reserve series is</span>
                <p className={styles.entryNote}>{flow.reserve.coverage_note}</p>
              </div>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

function share(value: number | null): string {
  if (value === null) return "\u2014";
  return `${(value * 100).toFixed(1)}%`;
}

function CrossPoolSection({ block }: { block: CrossPoolBlock }) {
  const windows = ["h24", "h6", "h1", "m30", "m15", "m5"].filter(
    (key) => block.windows[key],
  );
  const headKey = windows[0];
  const head = headKey ? block.windows[headKey] : undefined;

  return (
    <section className={styles.section} aria-labelledby="cross-pool">
      <div className={styles.sectionHead}>
        <h2 id="cross-pool">Cross-pool activity</h2>
        <p>
          Every known pool of this mint, summed one rolling window at a time. Pools are grouped by
          mint and each pool counts once per observation period. The launch pool is shown
          separately and is never added twice. Collection is forward-only.
        </p>
      </div>

      {!block.available || !head ? (
        <p className={styles.entryNote}>
          No cross-pool observation has been stored yet. Collection starts with the next feed read;
          activity from before that instant does not exist and is not inferred.
        </p>
      ) : (
        <>
          <div className={styles.grid}>
            <div>
              <span className={styles.componentLabel}>Observed volume, {head.window} rolling</span>
              <p className="mono">{usd(head.volume_usd)}</p>
            </div>
            <div>
              <span className={styles.componentLabel}>Buys / sells, {head.window} rolling</span>
              <p className="mono">
                {head.buys ?? "\u2014"} / {head.sells ?? "\u2014"}
              </p>
            </div>
            <div>
              <span className={styles.componentLabel}>Pools with observations</span>
              <p className="mono">
                {block.pools_with_observations} / {block.pools_total}
              </p>
            </div>
            <div>
              <span className={styles.componentLabel}>Largest pool share</span>
              <p className="mono">{share(head.largest_pool_share)}</p>
            </div>
          </div>

          <p className={styles.entryNote}>
            {head.coverage_note}.{" "}
            {head.volume_usd === null
              ? "A pool reported no volume for this window, so no total is shown. "
              : ""}
            Observed at {formatUtc(head.observed_at)}; period starts{" "}
            {formatUtc(head.period_start)} ({head.period_seconds / 60} minutes).
          </p>

          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>Rolling windows across pools</span>
              <ul>
                {windows.map((key) => {
                  const row = block.windows[key]!;
                  return (
                    <li key={key}>
                      <span>{key}</span>
                      <span className="mono">
                        {usd(row.volume_usd)} / {row.buys ?? "\u2014"} buys /{" "}
                        {row.sells ?? "\u2014"} sells / {row.pools_observed} of {row.pools_total}{" "}
                        pools
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Launch pool alone</span>
              <ul>
                <li>
                  <span>pool</span>
                  <span className="mono">
                    {head.canonical ? shortAddress(head.canonical.address, 4, 4) : "\u2014"}
                  </span>
                </li>
                <li>
                  <span>volume, {head.window}</span>
                  <span className="mono">{usd(head.canonical?.volume_usd ?? null)}</span>
                </li>
                <li>
                  <span>buys / sells</span>
                  <span className="mono">
                    {head.canonical?.buys ?? "\u2014"} / {head.canonical?.sells ?? "\u2014"}
                  </span>
                </li>
                <li>
                  <span>share of cross-pool total</span>
                  <span className="mono">{share(head.canonical?.share_of_total ?? null)}</span>
                </li>
              </ul>
            </div>
          </div>

          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>
                Pool contributions, {head.window} rolling
              </span>
              <ul>
                {head.pools.map((pool) => (
                  <li key={pool.address}>
                    <span className="mono">
                      {shortAddress(pool.address, 4, 4)}
                      {pool.is_canonical ? " (launch)" : ""} · {pool.dex ?? "unknown"}
                    </span>
                    <span className="mono">
                      {usd(pool.volume_usd)} / {share(pool.volume_share)} /{" "}
                      {pool.buys ?? "\u2014"} buys / {pool.sells ?? "\u2014"} sells
                    </span>
                  </li>
                ))}
                {head.pools_truncated ? (
                  <li>
                    <span>more pools</span>
                    <span className="mono">not listed</span>
                  </li>
                ) : null}
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Recent periods, {head.window}</span>
              <ul>
                {head.history.map((period) => (
                  <li key={period.observed_ts}>
                    <span className="mono">{formatUtc(period.observed_at)}</span>
                    <span className="mono">
                      {usd(period.volume_usd)} /{" "}
                      {period.volume_change_ratio === null
                        ? "no comparison"
                        : `${period.volume_change_ratio >= 0 ? "+" : ""}${(
                            period.volume_change_ratio * 100
                          ).toFixed(1)}%`}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

function outcomeValue(unit: string, value: number | null): string {
  if (value === null) return "\u2014";
  if (unit === "seconds") return formatAge(value);
  return `${(value * 100).toFixed(1)}%`;
}

function outcomeStatus(entry: OutcomeBenchmark): string {
  if (entry.status === "COMPUTED") return "percentile shown";
  if (entry.status === "ACCUMULATING") {
    return `accumulating (${entry.n_computed} of ${entry.peers_required} peers)`;
  }
  if (entry.status === "INSUFFICIENT_SAMPLE") {
    return `too few peers (${entry.n_computed} measured of ${entry.n_peers})`;
  }
  return "not measured for this token";
}

function OutcomesSection({ block }: { block: OutcomesBlock }) {
  return (
    <section className={styles.section} aria-labelledby="outcomes">
      <div className={styles.sectionHead}>
        <h2 id="outcomes">Historical benchmarking</h2>
        <p>
          This token&apos;s measured outcomes next to launches at the same stage. Each metric is
          compared in one window only. Peers share the launch day, DEX and quote asset when there
          are enough of them; otherwise the group widens to the launch week or month, and the level
          used is shown. A percentile of 60 means 60% of comparable launches had a lower value.
          This is a description of the past, not a forecast.
        </p>
      </div>

      {!block.available ? (
        <p className={styles.entryNote}>
          No percentile can be shown yet{block.benchmarks[0] ? `: ${block.benchmarks[0].coverage_note}.` : "."}{" "}
          Peer counts and reasons are listed below. A missing comparison is not a zero.
        </p>
      ) : null}

      <div className={styles.components}>
        <div>
          <span className={styles.componentLabel}>Token against its cohort</span>
          <ul>
            {block.benchmarks.map((entry) => (
              <li key={entry.key} className={styles.outcomeRow}>
                <div className={styles.outcomeHead}>
                  <span>{entry.label}</span>
                  <span className="mono">{outcomeValue(entry.unit, entry.value)}</span>
                </div>
                <p className={styles.outcomeDetail}>
                  {outcomeStatus(entry)}
                  {entry.status === "COMPUTED" && entry.p50 !== null ? (
                    <>
                      {" · "}median {outcomeValue(entry.unit, entry.p50)}
                      {" · "}p25–p75 {outcomeValue(entry.unit, entry.p25)} to{" "}
                      {outcomeValue(entry.unit, entry.p75)}
                      {" · "}percentile {Math.round((entry.percentile ?? 0) * 100)}
                      {" · "}{entry.n_computed} peers
                    </>
                  ) : null}
                </p>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <span className={styles.componentLabel}>How to read this</span>
          <p className={styles.entryNote}>{block.note}.</p>
          <ul>
            <li>
              <span>minimum peers</span>
              <span className="mono">20 measured launches</span>
            </li>
            <li>
              <span>self</span>
              <span className="mono">always excluded from the cohort</span>
            </li>
            <li>
              <span>missing values</span>
              <span className="mono">excluded, never counted as zero</span>
            </li>
            <li>
              <span>cohort window</span>
              <span className="mono">launch day, then week, then month</span>
            </li>
          </ul>
        </div>
      </div>
    </section>
  );
}

function StaleBanner({ freshness }: { freshness: Freshness }) {
  const run = freshness.last_observe;
  const age = run?.age_seconds ?? null;
  // Observe runs hourly; two missed runs means the stored values are no longer current.
  if (run && run.outcome === "ok" && age !== null && age <= 2 * 3600) return null;

  return (
    <section className={styles.banner} aria-label="Data freshness">
      <h2 className={styles.bannerTitle}>These values are not current</h2>
      <p>
        {run
          ? `The last observe run finished ${formatAge(age ?? 0)} ago with outcome ${run.outcome}.`
          : "No observe run has been recorded yet."}{" "}
        Every block below keeps its own observation time. Do not read them as live values.
      </p>
    </section>
  );
}

function coverageRows(metrics: TokenMetrics): Array<{ label: string; metric: Metric }> {
  const rows: Array<{ label: string; metric: Metric }> = ["1h", "6h", "24h", "7d"].map((horizon) => ({
    label: `price ${horizon}`,
    metric: metrics.price_change.horizons[horizon]!,
  }));
  rows.push({ label: "volume decay", metric: metrics.volume_decay.metric });
  rows.push({ label: "inactivity 24h", metric: metrics.inactivity_24h.metric });
  rows.push({ label: "intraday range", metric: metrics.intraday_range.metric });
  rows.push({ label: "volatility (hourly)", metric: metrics.volatility.metric });
  rows.push({ label: "max drawdown", metric: metrics.max_drawdown.metric });
  rows.push({ label: "time to peak", metric: metrics.time_to_peak.metric });
  return rows;
}

function Identity({ detail }: { detail: TokenDetail }) {
  const { token, canonical_pool: pool, pools, freshness } = detail;
  return (
    <header className={styles.identity}>
      <div className={styles.titleRow}>
        <div>
          <h1 className={styles.symbol}>{token.symbol ?? "No symbol"}</h1>
          {token.name ? <p className={styles.name}>{token.name}</p> : null}
        </div>
        <div className={styles.badges}>
          <StatusBadge status={token.state} label={token.state.toLowerCase()} />
          {token.identity_confidence ? (
            <StatusBadge
              status={token.identity_confidence === "HIGH" ? "COMPUTED" : "INSUFFICIENT_WINDOW"}
              label={`confidence ${token.identity_confidence.toLowerCase()}`}
            />
          ) : null}
          {!detail.history.complete ? (
            <StatusBadge status="GAP" label="incomplete history" />
          ) : null}
        </div>
      </div>

      <p className={`mono ${styles.mint}`}>{token.mint}</p>

      <dl className={styles.facts}>
        <div>
          <dt>Launched</dt>
          <dd className="mono">{formatUtc(token.launch_at)}</dd>
        </div>
        <div>
          <dt>Age</dt>
          <dd className="mono">{formatAge(token.age_seconds)}</dd>
        </div>
        <div>
          <dt>Launch day</dt>
          <dd className="mono">{token.launch_day}</dd>
        </div>
        <div>
          <dt>DEX</dt>
          <dd className="mono">{pool?.dex ?? "unresolved"}</dd>
        </div>
        <div>
          <dt>Quote asset</dt>
          <dd className="mono">{pool ? `${pool.quote_class}${pool.quote_symbol ? ` (${pool.quote_symbol})` : ""}` : "—"}</dd>
        </div>
        <div>
          <dt>Pools</dt>
          <dd className="mono">
            {formatCount(pools.total)} total · {pools.sibling} sibling · {pools.expansion} expansion
          </dd>
        </div>
        <div>
          <dt>Last observed</dt>
          <dd className="mono">{formatUtc(freshness.last_observed_at)}</dd>
        </div>
        <div>
          <dt>Observations</dt>
          <dd className="mono">{formatCount(token.observation_count)}</dd>
        </div>
      </dl>
    </header>
  );
}

/**
 * The API could not answer.
 *
 * Rendered here, inside the page, so the visitor sees this message with a plain HTTP 200 and a
 * working "try again" link. Throwing instead would let Next.js replace the whole page with its
 * bare `500 Internal Server Error` screen, which hides the reason and offers no way back.
 */
function ReadFailure({ mint }: { mint: string }) {
  return (
    <main className={`shell ${styles.state}`} role="alert">
      <h1 className={styles.stateTitle}>The launch data could not be read.</h1>
      <p className={styles.stateBody}>
        The API did not answer, or it returned an error. This page is not showing an empty result:
        nothing was invented to replace it.
      </p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <div className={styles.stateActions}>
        <Link className={styles.stateButton} href={`/token/${mint}`}>
          Try again
        </Link>
        <Link className={styles.back} href="/">
          Back to search
        </Link>
      </div>
      <p className={styles.stateHint}>If the API is still starting, this page will work once it answers.</p>
    </main>
  );
}

export default async function TokenPage({ params }: PageProps) {
  const { mint } = await params;

  if (!isValidMint(mint)) {
    return <NotObserved mint={mint} invalid />;
  }

  let detail: TokenDetail;
  let metrics: TokenMetrics;
  let benchmarks: Benchmarks;
  try {
    detail = await getToken(mint);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) {
      return <ReadFailure mint={mint} />;
    }
    // A valid mint Rigzy has never seen: discover it on demand, persist it, then re-read.
    // The loading skeleton above already told the user discovery is running.
    try {
      const resolved = await resolveToken(mint);
      if (!resolved.observed) {
        if (resolved.status === "budget_exhausted" || resolved.status === "rate_limited") {
          return (
            <ResolveFailure
              mint={mint}
              message="The provider budget or rate limit stopped this lookup. No data was invented. Try again later."
            />
          );
        }
        if (resolved.status === "api_failure" || resolved.status === "auth_failed") {
          return (
            <ResolveFailure
              mint={mint}
              message={resolved.message || "The data provider did not answer. No data was invented."}
            />
          );
        }
        return <NotObserved mint={mint} />;
      }
      detail = await getToken(mint);
    } catch (resolveError) {
      if (resolveError instanceof ApiError && resolveError.status === 422) {
        return <NotObserved mint={mint} invalid />;
      }
      return (
        <ResolveFailure
          mint={mint}
          message={
            resolveError instanceof ApiError
              ? resolveError.message
              : "The resolve request failed. No data was invented."
          }
        />
      );
    }
  }
  try {
    [metrics, benchmarks] = await Promise.all([getTokenMetrics(mint), getTokenBenchmarks(mint)]);
  } catch {
    return <ReadFailure mint={mint} />;
  }

  const { token, canonical_pool: pool } = detail;
  const horizons = metrics.price_change.horizons;

  return (
    <main className={`shell ${styles.page}`}>
      <Link className={styles.back} href="/">
        ← Rigzy
      </Link>

      <Identity detail={detail} />

      {!detail.history.complete ? (
        <section className={styles.banner} aria-label="History qualification">
          <h2 className={styles.bannerTitle}>This history is incomplete</h2>
          <ul>
            {detail.history.reasons.map((reason) => (
              <li key={reason.code}>
                <span className="mono">{reason.code}</span> — {reason.detail}
              </li>
            ))}
          </ul>
          <p>
            Values below are still measured, but a missing candle is reported as a gap, not as a
            flat or zero move.
          </p>
        </section>
      ) : null}

      <StaleBanner freshness={detail.freshness} />

      {token.flags.length > 0 ? (
        <section className={styles.flags} aria-label="Token flags">
          {token.flags.map((flag) => (
            <p key={flag.flag}>
              <span className="mono">{flag.flag}</span>
              {flag.detail ? ` — ${flag.detail}` : null}
            </p>
          ))}
        </section>
      ) : null}

      <section className={styles.section} aria-labelledby="performance">
        <div className={styles.sectionHead}>
          <h2 id="performance">Price performance</h2>
          <p>
            From the launch-hour open to the close of each horizon bucket. A horizon that has not
            closed is not a zero.
          </p>
        </div>
        <div className={styles.grid}>
          <MetricTile label="1 hour" metric={horizons["1h"]!} />
          <MetricTile label="6 hours" metric={horizons["6h"]!} />
          <MetricTile label="24 hours" metric={horizons["24h"]!} reversed={horizons["24h"]!.status === "COMPUTED"} />
          <MetricTile label="7 days" metric={horizons["7d"]!} />
        </div>
        {metrics.price_change.entry ? (
          <p className={styles.entryNote}>
            Entry open <span className="mono">{metrics.price_change.entry.value.toPrecision(6)}</span> in
            bucket <span className="mono">{formatUtc(metrics.price_change.entry.bucket_at)}</span>.
            Ratios are stored; the display is the percentage.
          </p>
        ) : (
          <p className={styles.entryNote}>No entry price was recorded, so no ratio can be formed.</p>
        )}
      </section>

      <section className={styles.section} aria-labelledby="behaviour">
        <div className={styles.sectionHead}>
          <h2 id="behaviour">Volume and activity</h2>
          <p>Measured on the canonical launch pool. Day 0 is partial by construction and never enters the ratio.</p>
        </div>
        <div className={styles.gridTwo}>
          <MetricTile label="Volume decay" metric={metrics.volume_decay.metric} tone="neutral" />
          <MetricTile label="Observed inactivity" metric={metrics.inactivity_24h.metric} tone="neutral" />
        </div>
        <div className={styles.components}>
          <div>
            <span className={styles.componentLabel}>Volume (USD)</span>
            <ul>
              <li>
                <span>day 0, partial</span>
                <span className="mono">{metrics.volume_decay.components.v0_partial?.toLocaleString("en-US") ?? "—"}</span>
              </li>
              <li>
                <span>day 1</span>
                <span className="mono">{metrics.volume_decay.components.v1?.toLocaleString("en-US") ?? "—"}</span>
              </li>
              <li>
                <span>day 7</span>
                <span className="mono">{metrics.volume_decay.components.v7?.toLocaleString("en-US") ?? "—"}</span>
              </li>
              <li>
                <span>day 30</span>
                <span className="mono">{metrics.volume_decay.components.v30?.toLocaleString("en-US") ?? "—"}</span>
              </li>
            </ul>
          </div>
          <div>
            <span className={styles.componentLabel}>Inactivity window</span>
            <ul>
              <li>
                <span>buckets observed</span>
                <span className="mono">{metrics.inactivity_24h.observed_buckets ?? "—"}</span>
              </li>
              <li>
                <span>buckets expected</span>
                <span className="mono">{metrics.inactivity_24h.expected_buckets ?? "—"}</span>
              </li>
              <li>
                <span>zero-volume buckets</span>
                <span className="mono">{metrics.inactivity_24h.zero_buckets ?? "—"}</span>
              </li>
            </ul>
          </div>
        </div>
      </section>

      <section className={styles.section} aria-labelledby="candle">
        <div className={styles.sectionHead}>
          <h2 id="candle">Candle analytics</h2>
          <p>
            Measured from the stored hourly candles. Range and volatility use the first 24 hours;
            drawdown and time to peak scan the closed candles since launch, capped at 7 days.
            Volatility is a standard deviation of hourly log returns and is not annualised. A
            window that is too young is not a zero.
          </p>
        </div>
        <div className={styles.grid}>
          <MetricTile label="Intraday range" metric={metrics.intraday_range.metric} tone="neutral" />
          <MetricTile label="Volatility, hourly" metric={metrics.volatility.metric} tone="neutral" />
          <MetricTile label="Max drawdown" metric={metrics.max_drawdown.metric} />
          <MetricTile label="Time to peak" metric={metrics.time_to_peak.metric} tone="neutral" />
        </div>
        <div className={styles.components}>
          <div>
            <span className={styles.componentLabel}>First 24 hours</span>
            <ul>
              <li>
                <span>entry open</span>
                <span className="mono">
                  {metrics.intraday_range.entry !== null
                    ? metrics.intraday_range.entry.toPrecision(6)
                    : "\u2014"}
                </span>
              </li>
              <li>
                <span>high</span>
                <span className="mono">
                  {metrics.intraday_range.high !== null
                    ? metrics.intraday_range.high.toPrecision(6)
                    : "\u2014"}
                </span>
              </li>
              <li>
                <span>low</span>
                <span className="mono">
                  {metrics.intraday_range.low !== null
                    ? metrics.intraday_range.low.toPrecision(6)
                    : "\u2014"}
                </span>
              </li>
              <li>
                <span>buckets observed / expected</span>
                <span className="mono">
                  {metrics.intraday_range.observed_buckets ?? "\u2014"} /{" "}
                  {metrics.intraday_range.expected_buckets ?? "\u2014"}
                </span>
              </li>
              <li>
                <span>hourly log returns</span>
                <span className="mono">{metrics.volatility.returns ?? "\u2014"}</span>
              </li>
            </ul>
          </div>
          <div>
            <span className={styles.componentLabel}>Peak and trough</span>
            <ul>
              <li>
                <span>peak close</span>
                <span className="mono">
                  {metrics.max_drawdown.peak !== null
                    ? metrics.max_drawdown.peak.toPrecision(6)
                    : "\u2014"}
                </span>
              </li>
              <li>
                <span>peak at</span>
                <span className="mono">{formatUtc(metrics.max_drawdown.peak_at)}</span>
              </li>
              <li>
                <span>trough close</span>
                <span className="mono">
                  {metrics.max_drawdown.trough !== null
                    ? metrics.max_drawdown.trough.toPrecision(6)
                    : "\u2014"}
                </span>
              </li>
              <li>
                <span>trough at</span>
                <span className="mono">{formatUtc(metrics.max_drawdown.trough_at)}</span>
              </li>
              <li>
                <span>buckets observed / expected</span>
                <span className="mono">
                  {metrics.max_drawdown.observed_buckets ?? "\u2014"} /{" "}
                  {metrics.max_drawdown.expected_buckets ?? "\u2014"}
                </span>
              </li>
            </ul>
          </div>
        </div>
      </section>

      {detail.flow ? <FlowSection flow={detail.flow} /> : null}
      {detail.cross_pool ? <CrossPoolSection block={detail.cross_pool} /> : null}
      {detail.outcomes ? <OutcomesSection block={detail.outcomes} /> : null}

      <section className={styles.section} aria-labelledby="cohort">
        <div className={styles.sectionHead}>
          <h2 id="cohort">Cohort comparison</h2>
          <p>
            Percentile is (peers below + half the peers equal) divided by the peer count. At least{" "}
            {benchmarks.rules.peer_minimum} comparable launches are needed. Initial liquidity is
            never a matching key. This section reads the frozen hourly snapshot; Historical
            benchmarking above ranks the same price series from the current stored values, so the
            two peer counts can differ.
          </p>
        </div>
        <CohortPanel slots={benchmarks.horizons} />
        <p className={styles.entryNote}>
          Percentile rules: {benchmarks.rules.percentile}. Levels: {benchmarks.rules.levels}. Snapshot{" "}
          {formatUtc(benchmarks.snapshot_at)}.
        </p>
      </section>

      <section className={styles.section} aria-labelledby="coverage">
        <div className={styles.sectionHead}>
          <h2 id="coverage">Data coverage</h2>
          <p>Every row states its own status, scope and timestamps. Nothing here is inferred.</p>
        </div>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                <th scope="col">Status</th>
                <th scope="col">Scope</th>
                <th scope="col">Bucket</th>
                <th scope="col">Retrieved</th>
                <th scope="col">Computed</th>
              </tr>
            </thead>
            <tbody>
              {coverageRows(metrics).map((row) => (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  <td>
                    <StatusBadge status={row.metric.status} onIvory />
                  </td>
                  <td className="mono">{row.metric.series_scope ?? "—"}</td>
                  <td className="mono">{formatUtc(row.metric.bucket_at)}</td>
                  <td className="mono">{formatUtc(row.metric.retrieved_at)}</td>
                  <td className="mono">{formatUtc(row.metric.computed_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {metrics.inactivity_24h.metric.note ? (
          <p className={styles.entryNote}>{metrics.inactivity_24h.metric.note}</p>
        ) : null}
      </section>

      <section className={styles.section} aria-labelledby="pool">
        <div className={styles.sectionHead}>
          <h2 id="pool">Canonical launch pool</h2>
          <p>The earliest pool of this mint. It is the scope of every core metric above; sibling and expansion pools are never folded into those values.</p>
        </div>
        {pool ? (
          <>
            <p className={`mono ${styles.poolAddress}`}>{pool.address}</p>
            <dl className={styles.facts}>
              <div>
                <dt>Created</dt>
                <dd className="mono">{formatUtc(pool.created_at)}</dd>
              </div>
              <div>
                <dt>DEX</dt>
                <dd className="mono">{pool.dex}</dd>
              </div>
              <div>
                <dt>Reserve now</dt>
                <dd className="mono">
                  {pool.reserve_usd_current === null
                    ? "—"
                    : `$${pool.reserve_usd_current.toLocaleString("en-US", { maximumFractionDigits: 0 })}`}
                </dd>
              </div>
              <div>
                <dt>Reserve note</dt>
                <dd>{pool.reserve_note}</dd>
              </div>
              <div>
                <dt>Read at</dt>
                <dd className="mono">{formatUtc(pool.reserve_usd_at)}</dd>
              </div>
            </dl>
          </>
        ) : (
          <p className={styles.entryNote}>
            No canonical pool was resolved for this mint, so no candle series could be measured.
          </p>
        )}
      </section>

      <section className={styles.freshness} aria-label="Freshness">
        <p>
          Latest metric computation <span className="mono">{formatUtc(metrics.computed_at)}</span>.
          Last observe run{" "}
          <span className="mono">
            {metrics.freshness.last_observe
              ? `${metrics.freshness.last_observe.outcome} at ${formatUtc(metrics.freshness.last_observe.finished_at)}`
              : "not recorded"}
          </span>
          .
        </p>
      </section>
    </main>
  );
}
