import type { Metadata } from "next";
import Link from "next/link";

import { CohortPanel } from "@/components/CohortPanel";
import { FlowWindowPicker } from "@/components/ChartPanels";
import { BarChart, BulletScale, SeriesChart, type ChartPoint } from "@/components/charts";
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
  type OutcomesBlock,
  type TokenDetail,
  type TokenMetrics,
} from "@/lib/api";
import { formatAge, formatCount, formatUtc, isValidMint, shortAddress } from "@/lib/format";
import {
  cohortInterpretation,
  crossPoolInterpretation,
  drawdownInterpretation,
  flowInterpretation,
  inactivityInterpretation,
  keyFindings,
  outcomeInterpretation,
  priceInterpretation,
  rangeInterpretation,
  timeToPeakInterpretation,
  volatilityInterpretation,
  volumeInterpretation,
} from "@/lib/interpret";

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

function usd(value: number | null): string {
  if (value === null) return "—";
  return `$${value.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
}

function usdFull(value: number): string {
  return `$${value.toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
}

function Reading({ children }: { children: React.ReactNode }) {
  return <p className={styles.reading}>{children}</p>;
}

function SectionHead({ id, title, lead }: { id: string; title: string; lead: string }) {
  return (
    <div className={styles.sectionHead}>
      <h2 id={id}>{title}</h2>
      <p>{lead}</p>
    </div>
  );
}

function RawDetails({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className={styles.rawDetails}>
      <summary className={styles.rawSummary} title="Show the exact stored values behind the charts">
        {title}
      </summary>
      <div className={styles.rawBody}>{children}</div>
    </details>
  );
}

function KeyFindings({ findings }: { findings: string[] }) {
  if (findings.length === 0) return null;
  return (
    <section className={styles.findings} aria-labelledby="findings">
      <h2 id="findings" className={styles.findingsTitle}>
        What the evidence says
      </h2>
      <ul className={styles.findingList}>
        {findings.map((finding) => (
          <li key={finding.slice(0, 48)}>{finding}</li>
        ))}
      </ul>
    </section>
  );
}

function FlowSection({ flow }: { flow: FlowBlock }) {
  const order = ["h24", "h6", "h1", "m30", "m15", "m5"];
  const labelFor: Record<string, string> = {
    h24: "24 hours",
    h6: "6 hours",
    h1: "1 hour",
    m30: "30 minutes",
    m15: "15 minutes",
    m5: "5 minutes",
  };
  const windows = order
    .filter((key) => flow.windows[key])
    .map((key) => {
      const row = flow.windows[key]!;
      return {
        key,
        label: labelFor[key] ?? key,
        buyShare: row.buy_share,
        buys: row.buys,
        sells: row.sells,
      };
    });
  const h24 = flow.windows.h24;

  return (
    <section className={styles.section} aria-labelledby="flow">
      <SectionHead
        id="flow"
        title="Trading flow, right now"
        lead="Rolling buy/sell windows at the instant Rigzy read this pool. They are the feed's totals, not individual trades, and collection is forward-only."
      />
      {!flow.available ? (
        <Reading>{flowInterpretation(flow)}</Reading>
      ) : (
        <>
          <FlowWindowPicker windows={windows} />
          <Reading>{flowInterpretation(flow)}</Reading>
          <RawDetails title="Raw flow values and coverage">
            <div className={styles.components}>
              <div>
                <span className={styles.componentLabel}>Rolling windows</span>
                <ul>
                  {windows.map((w) => {
                    const row = flow.windows[w.key]!;
                    return (
                      <li key={w.key}>
                        <span>{w.label}</span>
                        <span className="mono">
                          {row.buys ?? "—"} buys / {row.sells ?? "—"} sells / {usd(row.volume_usd)} /{" "}
                          {row.unique_traders ?? "—"} traders
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
              <div>
                <span className={styles.componentLabel}>Coverage</span>
                <ul>
                  <li><span>observations</span><span className="mono">{flow.observations}</span></li>
                  <li><span>first observed</span><span className="mono">{formatUtc(flow.first_observed_at)}</span></li>
                  <li><span>latest observed</span><span className="mono">{formatUtc(flow.observed_at)}</span></li>
                  <li><span>FDV (24h read)</span><span className="mono">{usd(h24?.fdv_usd ?? null)}</span></li>
                  <li><span>market cap (24h read)</span><span className="mono">{usd(h24?.market_cap_usd ?? null)}</span></li>
                  <li><span>base price (24h read)</span><span className="mono">{h24?.base_price_usd != null ? h24.base_price_usd.toPrecision(6) : "—"}</span></li>
                  {flow.reserve ? (
                    <>
                      <li><span>reserve first</span><span className="mono">{usd(flow.reserve.first_reserve_usd)} at {formatUtc(flow.reserve.first_observed_at)}</span></li>
                      <li><span>reserve latest</span><span className="mono">{usd(flow.reserve.last_reserve_usd)} at {formatUtc(flow.reserve.last_observed_at)}</span></li>
                      <li><span>reserve change</span><span className="mono">{flow.reserve.change_ratio === null ? "not measurable yet" : `${(flow.reserve.change_ratio * 100).toFixed(1)}%`}</span></li>
                    </>
                  ) : null}
                </ul>
                {flow.reserve ? <p className={styles.entryNote}>{flow.reserve.coverage_note}</p> : null}
              </div>
            </div>
          </RawDetails>
        </>
      )}
    </section>
  );
}

function shareText(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function CrossPoolSection({ block }: { block: CrossPoolBlock }) {
  const head = block.windows.h24 ?? block.windows.h6 ?? block.windows.h1;
  const volumePoints: ChartPoint[] = head
    ? head.history
        .filter((p) => p.volume_usd !== null)
        .map((p) => ({
          at: p.observed_at,
          label: "Observed volume",
          value: p.volume_usd!,
          display: usdFull(p.volume_usd!),
        }))
    : [];
  const poolBars: ChartPoint[] =
    head?.pools
      .filter((p) => p.volume_usd !== null && p.volume_usd > 0)
      .slice(0, 8)
      .map((p) => ({
        at: head.observed_at,
        label: `${shortAddress(p.address, 4, 4)}${p.is_canonical ? " (launch)" : ""}`,
        value: p.volume_usd!,
        display: usdFull(p.volume_usd!),
      })) ?? [];

  return (
    <section className={styles.section} aria-labelledby="cross-pool">
      <SectionHead
        id="cross-pool"
        title="Activity across all pools"
        lead="Every known pool of this mint, summed one rolling window at a time. The launch pool is kept separate and is never added twice. Collection is forward-only."
      />
      {!block.available || !head ? (
        <Reading>{crossPoolInterpretation(block)}</Reading>
      ) : (
        <>
          <div className={styles.chartStack}>
            <SeriesChart
              title="Cross-pool volume over recent observations"
              unit={`USD per ${head.window} window`}
              points={[...volumePoints].reverse()}
              emptyText="Fewer than two stored observations have a volume, so no trend line can be drawn. The totals below remain available."
              format="usd"
            />
            <Reading>{crossPoolInterpretation(block)}</Reading>
            <BarChart
              title={`Volume by pool (${head.window} rolling)`}
              unit="USD"
              points={poolBars}
              emptyText="No pool reported a positive volume for this window, so no distribution is drawn."
              format="usd"
            />
            <p className={styles.chartNote}>
              Observed at {formatUtc(head.observed_at)}; period starts {formatUtc(head.period_start)} ({head.period_seconds / 60} minutes).{" "}
              {head.coverage_note}.
            </p>
          </div>
          <RawDetails title="Raw cross-pool values">
            <div className={styles.components}>
              <div>
                <span className={styles.componentLabel}>Observed volume, {head.window} rolling</span>
                <ul>
                  <li><span>volume</span><span className="mono">{usd(head.volume_usd)}</span></li>
                  <li><span>buys / sells</span><span className="mono">{head.buys ?? "—"} / {head.sells ?? "—"}</span></li>
                  <li><span>pools with observations</span><span className="mono">{block.pools_with_observations} / {block.pools_total}</span></li>
                  <li><span>largest pool share</span><span className="mono">{shareText(head.largest_pool_share)}</span></li>
                  <li><span>launch pool volume</span><span className="mono">{usd(head.canonical?.volume_usd ?? null)}</span></li>
                  <li><span>launch pool share of total</span><span className="mono">{shareText(head.canonical?.share_of_total ?? null)}</span></li>
                </ul>
              </div>
              <div>
                <span className={styles.componentLabel}>Pool contributions, {head.window}</span>
                <ul>
                  {poolBars.length > 0
                    ? head.pools.slice(0, 12).map((pool) => (
                        <li key={pool.address}>
                          <span className="mono">
                            {shortAddress(pool.address, 4, 4)}
                            {pool.is_canonical ? " (launch)" : ""} · {pool.dex ?? "unknown"}
                          </span>
                          <span className="mono">
                            {usd(pool.volume_usd)} / {shareText(pool.volume_share)}
                          </span>
                        </li>
                      ))
                    : <li><span>No positive-volume pools in this window.</span></li>}
                  {head.pools_truncated ? (
                    <li><span>more pools</span><span className="mono">not listed</span></li>
                  ) : null}
                </ul>
              </div>
            </div>
          </RawDetails>
        </>
      )}
    </section>
  );
}

function outcomeDisplay(unit: string, value: number | null): string {
  if (value === null) return "—";
  if (unit === "seconds") return formatAge(value);
  return `${(value * 100).toFixed(1)}%`;
}

function OutcomesSection({ block }: { block: OutcomesBlock }) {
  const computed = block.benchmarks.filter((b) => b.status === "COMPUTED");
  return (
    <section className={styles.section} aria-labelledby="outcomes">
      <SectionHead
        id="outcomes"
        title="How this launch compares"
        lead="Each measured outcome placed against launches at the same stage. A percentile of 60 means 60% of comparable launches had a lower value. This describes the past; it is not a forecast."
      />
      {computed.length > 0 ? (
        <div className={styles.chartStack}>
          {computed.map((entry) => (
            <div key={entry.key}>
              <BulletScale
                title={`${entry.label} — this token vs comparable launches`}
                unit={entry.unit === "seconds" ? "time after launch" : "percent"}
                value={entry.value}
                valueDisplay={outcomeDisplay(entry.unit, entry.value)}
                p25={entry.p25}
                p50={entry.p50}
                p75={entry.p75}
                p90={entry.p90}
                min={entry.min_value}
                max={entry.max_value}
                format={entry.unit === "seconds" ? "seconds" : "percent"}
              />
              <Reading>{outcomeInterpretation(entry)}</Reading>
            </div>
          ))}
        </div>
      ) : (
        <Reading>
          No percentile can be shown yet
          {block.benchmarks[0] ? `: ${block.benchmarks[0].coverage_note}.` : "."} A missing comparison is not
          a zero. The measured values and peer counts are in the raw panel below.
        </Reading>
      )}
      <RawDetails title="Raw benchmarking values and peer counts">
        <div className={styles.components}>
          <div>
            <span className={styles.componentLabel}>Token against its cohort</span>
            <ul>
              {block.benchmarks.map((entry) => (
                <li key={entry.key} className={styles.outcomeRow}>
                  <div className={styles.outcomeHead}>
                    <span>{entry.label}</span>
                    <span className="mono">{outcomeDisplay(entry.unit, entry.value)}</span>
                  </div>
                  <p className={styles.outcomeDetail}>{outcomeInterpretation(entry)}</p>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <span className={styles.componentLabel}>How to read this</span>
            <p className={styles.entryNote}>{block.note}.</p>
            <ul>
              <li><span>minimum peers</span><span className="mono">20 measured launches</span></li>
              <li><span>self</span><span className="mono">always excluded from the cohort</span></li>
              <li><span>missing values</span><span className="mono">excluded, never counted as zero</span></li>
              <li><span>cohort window</span><span className="mono">launch day, then week, then month</span></li>
            </ul>
          </div>
        </div>
      </RawDetails>
    </section>
  );
}

function StaleBanner({ freshness }: { freshness: Freshness }) {
  const run = freshness.last_observe;
  const age = run?.age_seconds ?? null;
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
        <div><dt>Launched</dt><dd className="mono">{formatUtc(token.launch_at)}</dd></div>
        <div><dt>Age</dt><dd className="mono">{formatAge(token.age_seconds)}</dd></div>
        <div><dt>Launch day</dt><dd className="mono">{token.launch_day}</dd></div>
        <div><dt>DEX</dt><dd className="mono">{pool?.dex ?? "unresolved"}</dd></div>
        <div><dt>Quote asset</dt><dd className="mono">{pool ? `${pool.quote_class}${pool.quote_symbol ? ` (${pool.quote_symbol})` : ""}` : "—"}</dd></div>
        <div><dt>Pools</dt><dd className="mono">{formatCount(pools.total)} total · {pools.sibling} sibling · {pools.expansion} expansion</dd></div>
        <div><dt>Last observed</dt><dd className="mono">{formatUtc(freshness.last_observed_at)}</dd></div>
        <div><dt>Observations</dt><dd className="mono">{formatCount(token.observation_count)}</dd></div>
      </dl>
    </header>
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
        if (resolved.status === "api_failure" || resolved.status === "auth_failure" || resolved.status === "auth_failed") {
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
  const outcomes = detail.outcomes ?? { available: false, benchmarks: [], note: "" };

  const pricePoints: ChartPoint[] = (["1h", "6h", "24h", "7d"] as const).flatMap((key): ChartPoint[] => {
    const m = horizons[key];
    if (!m || m.status !== "COMPUTED") return [];
    return [
      {
        at: m.bucket_at ?? detail.token.launch_at,
        label: key === "1h" ? "1 hour" : key === "6h" ? "6 hours" : key === "24h" ? "24 hours" : "7 days",
        value: m.value,
        display: m.display,
      },
    ];
  });

  const c = metrics.volume_decay.components;
  const volumePoints: ChartPoint[] = (
    [
      { key: "v1", label: "Day 1", dateAfterDays: 1 },
      { key: "v7", label: "Day 7", dateAfterDays: 7 },
      { key: "v30", label: "Day 30", dateAfterDays: 30 },
    ] as const
  ).flatMap((row): ChartPoint[] => {
    const value = c[row.key];
    if (value === null || value === undefined) return [];
    const at = new Date(detail.token.launch_ts * 1000 + row.dateAfterDays * 86400 * 1000).toISOString();
    return [{ at, label: row.label, value, display: usdFull(value) }];
  });

  const findings = keyFindings(metrics, detail.flow, outcomes, benchmarks.horizons);
  const priceLines = priceInterpretation(metrics);

  return (
    <main className={`shell ${styles.page}`}>
      <Link className={styles.back} href="/" title="Back to the Rigzy search">
        ← Rigzy
      </Link>

      <Identity detail={detail} />

      <KeyFindings findings={findings} />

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
          <p>Values below are still measured, but a missing candle is reported as a gap, not as a flat or zero move.</p>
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
        <SectionHead
          id="performance"
          title="Price performance since launch"
          lead="Change from the launch-hour open to the close of each horizon. A horizon that has not closed is not a zero."
        />
        <SeriesChart
          title="Price change at each closed horizon"
          unit="change from launch-hour open (%)"
          points={pricePoints}
          emptyText="No horizon is measured for this token. The provider holds no series for this launch window, so Rigzy draws no line rather than inventing one. See the readings below."
          format="percent"
          signed
        />
        <div className={styles.readings}>
          {priceLines.map((line) => (
            <Reading key={line.slice(0, 40)}>{line}</Reading>
          ))}
        </div>
        <RawDetails title="Raw price values">
          <div className={styles.grid}>
            <MetricTile label="1 hour" metric={horizons["1h"]!} />
            <MetricTile label="6 hours" metric={horizons["6h"]!} />
            <MetricTile label="24 hours" metric={horizons["24h"]!} reversed={horizons["24h"]!.status === "COMPUTED"} />
            <MetricTile label="7 days" metric={horizons["7d"]!} />
          </div>
          {metrics.price_change.entry ? (
            <p className={styles.entryNote}>
              Entry open <span className="mono">{metrics.price_change.entry.value.toPrecision(6)}</span> in bucket{" "}
              <span className="mono">{formatUtc(metrics.price_change.entry.bucket_at)}</span>.
            </p>
          ) : (
            <p className={styles.entryNote}>No entry price was recorded, so no ratio can be formed.</p>
          )}
        </RawDetails>
      </section>

      <section className={styles.section} aria-labelledby="behaviour">
        <SectionHead
          id="behaviour"
          title="Volume and activity"
          lead="Measured on the canonical launch pool. Day 0 is partial by construction and never enters the ratio."
        />
        <div className={styles.chartStack}>
          <BarChart
            title="Trading volume by day since launch"
            unit="USD volume"
            points={volumePoints}
            emptyText="Day 1 and day 7 volumes are not both stored, so no decay ratio can be measured."
            format="usd"
          />
          <Reading>{volumeInterpretation(metrics, detail.token.launch_ts)}</Reading>
          <Reading>{inactivityInterpretation(metrics)}</Reading>
        </div>
        <RawDetails title="Raw volume and inactivity values">
          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>Volume (USD)</span>
              <ul>
                <li><span>day 0, partial</span><span className="mono">{c.v0_partial?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 1</span><span className="mono">{c.v1?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 7</span><span className="mono">{c.v7?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 30</span><span className="mono">{c.v30?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>decay ratio</span><span className="mono">{metrics.volume_decay.metric.display ?? metrics.volume_decay.metric.status_text}</span></li>
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Inactivity window</span>
              <ul>
                <li><span>buckets observed</span><span className="mono">{metrics.inactivity_24h.observed_buckets ?? "—"}</span></li>
                <li><span>buckets expected</span><span className="mono">{metrics.inactivity_24h.expected_buckets ?? "—"}</span></li>
                <li><span>zero-volume buckets</span><span className="mono">{metrics.inactivity_24h.zero_buckets ?? "—"}</span></li>
              </ul>
              {metrics.inactivity_24h.metric.note ? <p className={styles.entryNote}>{metrics.inactivity_24h.metric.note}</p> : null}
            </div>
          </div>
        </RawDetails>
      </section>

      <section className={styles.section} aria-labelledby="candle">
        <SectionHead
          id="candle"
          title="Price path shape"
          lead="Range and volatility use the first 24 hours; drawdown and time to peak scan closed candles since launch, capped at 7 days. Volatility is not annualised."
        />
        <div className={styles.chartStack}>
          <Reading>{rangeInterpretation(metrics)}</Reading>
          <Reading>{volatilityInterpretation(metrics)}</Reading>
          <Reading>{drawdownInterpretation(metrics)}</Reading>
          <Reading>{timeToPeakInterpretation(metrics)}</Reading>
        </div>
        <RawDetails title="Raw candle values">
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
                <li><span>entry open</span><span className="mono">{metrics.intraday_range.entry !== null ? metrics.intraday_range.entry.toPrecision(6) : "—"}</span></li>
                <li><span>high</span><span className="mono">{metrics.intraday_range.high !== null ? metrics.intraday_range.high.toPrecision(6) : "—"}</span></li>
                <li><span>low</span><span className="mono">{metrics.intraday_range.low !== null ? metrics.intraday_range.low.toPrecision(6) : "—"}</span></li>
                <li><span>buckets observed / expected</span><span className="mono">{metrics.intraday_range.observed_buckets ?? "—"} / {metrics.intraday_range.expected_buckets ?? "—"}</span></li>
                <li><span>hourly log returns</span><span className="mono">{metrics.volatility.returns ?? "—"}</span></li>
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Peak and trough</span>
              <ul>
                <li><span>peak close</span><span className="mono">{metrics.max_drawdown.peak !== null ? metrics.max_drawdown.peak.toPrecision(6) : "—"}</span></li>
                <li><span>peak at</span><span className="mono">{formatUtc(metrics.max_drawdown.peak_at)}</span></li>
                <li><span>trough close</span><span className="mono">{metrics.max_drawdown.trough !== null ? metrics.max_drawdown.trough.toPrecision(6) : "—"}</span></li>
                <li><span>trough at</span><span className="mono">{formatUtc(metrics.max_drawdown.trough_at)}</span></li>
                <li><span>buckets observed / expected</span><span className="mono">{metrics.max_drawdown.observed_buckets ?? "—"} / {metrics.max_drawdown.expected_buckets ?? "—"}</span></li>
              </ul>
            </div>
          </div>
        </RawDetails>
      </section>

      {detail.flow ? <FlowSection flow={detail.flow} /> : null}
      {detail.cross_pool ? <CrossPoolSection block={detail.cross_pool} /> : null}
      <OutcomesSection block={outcomes} />

      <section className={styles.section} aria-labelledby="cohort">
        <SectionHead
          id="cohort"
          title="Cohort comparison"
          lead={`Percentile is (peers below + half the peers equal) divided by the peer count. At least ${benchmarks.rules.peer_minimum} comparable launches are needed. Initial liquidity is never a matching key. This section reads the frozen hourly snapshot, so its peer counts can differ from the benchmarking above.`}
        />
        <div className={styles.readings}>
          {benchmarks.horizons.map((slot) => (
            <Reading key={slot.horizon}>{cohortInterpretation(slot)}</Reading>
          ))}
        </div>
        <CohortPanel slots={benchmarks.horizons} />
        <p className={styles.entryNote}>
          Percentile rules: {benchmarks.rules.percentile}. Levels: {benchmarks.rules.levels}. Snapshot{" "}
          {formatUtc(benchmarks.snapshot_at)}.
        </p>
      </section>

      <section className={styles.section} aria-labelledby="coverage">
        <SectionHead
          id="coverage"
          title="Data coverage"
          lead="Every row states its own status, scope and timestamps. Nothing here is inferred."
        />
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
                  <td><StatusBadge status={row.metric.status} onIvory /></td>
                  <td className="mono">{row.metric.series_scope ?? "—"}</td>
                  <td className="mono">{formatUtc(row.metric.bucket_at)}</td>
                  <td className="mono">{formatUtc(row.metric.retrieved_at)}</td>
                  <td className="mono">{formatUtc(row.metric.computed_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className={styles.section} aria-labelledby="pool">
        <SectionHead
          id="pool"
          title="Canonical launch pool"
          lead="The earliest pool of this mint. It is the scope of every core metric above; sibling and expansion pools are never folded into those values."
        />
        {pool ? (
          <>
            <p className={`mono ${styles.poolAddress}`}>{pool.address}</p>
            <dl className={styles.facts}>
              <div><dt>Created</dt><dd className="mono">{formatUtc(pool.created_at)}</dd></div>
              <div><dt>DEX</dt><dd className="mono">{pool.dex}</dd></div>
              <div><dt>Reserve now</dt><dd className="mono">{pool.reserve_usd_current === null ? "—" : `$${pool.reserve_usd_current.toLocaleString("en-US", { maximumFractionDigits: 0 })}`}</dd></div>
              <div><dt>Reserve note</dt><dd>{pool.reserve_note}</dd></div>
              <div><dt>Read at</dt><dd className="mono">{formatUtc(pool.reserve_usd_at)}</dd></div>
            </dl>
          </>
        ) : (
          <p className={styles.entryNote}>No canonical pool was resolved for this mint, so no candle series could be measured.</p>
        )}
      </section>

      <section className={styles.freshness} aria-label="Freshness">
        <p>
          Latest metric computation <span className="mono">{formatUtc(metrics.computed_at)}</span>. Last observe run{" "}
          <span className="mono">
            {metrics.freshness.last_observe
              ? `${metrics.freshness.last_observe.outcome} at ${formatUtc(metrics.freshness.last_observe.finished_at)}`
              : "not recorded"}
          </span>.
        </p>
      </section>
    </main>
  );
}
