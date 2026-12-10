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
  type Benchmarks,
  type Metric,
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
      <p className="eyebrow">{invalid ? "Invalid input" : "Not observed"}</p>
      <h1 className={styles.stateTitle}>
        {invalid ? "That is not a Solana mint address." : "Rigzy has not observed this mint."}
      </h1>
      <p className={styles.stateBody}>
        {invalid
          ? "A mint is 32 to 44 base58 characters. It never contains 0, O, I or l."
          : "Rigzy sees launches from its own discovery feed. A token that launched before the feed started, or never traded, may be absent. Nothing is fabricated to fill the page."}
      </p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <Link className={styles.back} href="/">
        Search another mint
      </Link>
    </main>
  );
}

function coverageRows(metrics: TokenMetrics): Array<{ label: string; metric: Metric }> {
  const rows: Array<{ label: string; metric: Metric }> = ["1h", "6h", "24h", "7d"].map((horizon) => ({
    label: `price ${horizon}`,
    metric: metrics.price_change.horizons[horizon]!,
  }));
  rows.push({ label: "volume decay", metric: metrics.volume_decay.metric });
  rows.push({ label: "inactivity 24h", metric: metrics.inactivity_24h.metric });
  return rows;
}

function Identity({ detail }: { detail: TokenDetail }) {
  const { token, canonical_pool: pool, pools, freshness } = detail;
  return (
    <header className={styles.identity}>
      <div className={styles.titleRow}>
        <div>
          <p className="eyebrow">Launch analysis</p>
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
      <p className="eyebrow">Read error</p>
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
    [metrics, benchmarks] = await Promise.all([getTokenMetrics(mint), getTokenBenchmarks(mint)]);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      return <NotObserved mint={mint} />;
    }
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
          <MetricTile label="24 hours" metric={horizons["24h"]!} />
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

      <section className={styles.section} aria-labelledby="cohort">
        <div className={styles.sectionHead}>
          <h2 id="cohort">Cohort comparison</h2>
          <p>
            Percentile is (peers below + half the peers equal) divided by the peer count. At least{" "}
            {benchmarks.rules.peer_minimum} comparable launches are needed. Initial liquidity is
            never a matching key.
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
                    <StatusBadge status={row.metric.status} />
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
          <p>One pool per mint. Sibling and expansion pools are counted but never merged into a metric.</p>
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
